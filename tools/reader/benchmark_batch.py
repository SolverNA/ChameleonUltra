#!/usr/bin/env python3
"""Compare ordinary RPC with batch RPC using an exported, already known-key 1K card."""
import argparse
import contextlib
import io
import json
from pathlib import Path
import struct
import sys
import time

sys.dont_write_bytecode = True
from benchmark import CLI, require
from benchmark_dump import load_known_keys, summarize

BATCH = 1990
SUCCESS = 0x68
# command: (request bytes, successful response bytes; None means nonempty text)
COMMANDS = {1000: (0, 2), 1002: (0, 1), 1017: (0, None),
            1018: (0, 1), 1033: (0, 1), 2008: (8, 16)}


def expected_status(command):
    return 0 if command == 2008 else SUCCESS


def encode_batch(operations, version=1, uid=None):
    require(1 <= len(operations) <= 32)
    require(version in (1, 2))
    payload = bytearray([version, len(operations)])
    if version == 2:
        require(isinstance(uid, bytes) and len(uid) in (4, 7, 10))
        payload.append(len(uid))
        payload.extend(uid)
    else:
        require(uid is None)
    for command, data in operations:
        require(command in COMMANDS and len(data) == COMMANDS[command][0])
        if command == 2008:
            require(data[0] in (0x60, 0x61) and data[1] < 64)
        payload.extend(struct.pack('!HH', command, len(data)))
        payload.extend(data)
    require(len(payload) <= 4096)
    return bytes(payload)


def validate_result(command, status, data):
    require(command in COMMANDS and 0 <= status <= 0xffff)
    size = COMMANDS[command][1]
    require(len(data) <= (4096 if size is None else size))
    if status == expected_status(command):
        require(len(data) > 0 if size is None else len(data) == size)
        if command == 1002:
            require(data in (b'\x00', b'\x01'))


def parse_batch(response, operations, version=1):
    require(response.cmd == BATCH and response.status == SUCCESS)
    data = response.data
    require(4 <= len(data) <= 4096)
    require(version in (1, 2) and 1 <= len(operations) <= 32)
    returned_version, requested, executed, stop = data[:4]
    require(returned_version == version and requested == len(operations) and 1 <= executed <= requested)
    require(stop in (0, 1, 2))
    require(stop != 0 or executed == requested)
    results, offset = [], 4
    for index in range(executed):
        require(offset + 6 <= len(data))
        command, status, size = struct.unpack_from('!HHH', data, offset)
        offset += 6
        require(command == operations[index][0] and offset + size <= len(data))
        value = bytes(data[offset:offset + size])
        offset += size
        validate_result(command, status, value)
        failed = status != expected_status(command)
        require(failed == (stop != 0 and index == executed - 1))
        results.append((status, value))
    require(offset == len(data) and stop != 2)
    return results, stop


def read_blocks(run, keys, chunk_size, stats):
    blocks = {}
    next_block = 0
    while next_block < 64:
        numbers = list(range(next_block, min(64, next_block + chunk_size)))
        operations = [(2008, bytes([0x60, n]) + keys[2 * (n // 4)]) for n in numbers]
        results, stop = run(operations)
        require(1 <= len(results) <= len(numbers))
        for number, (status, data) in zip(numbers, results):
            if status != 0:
                stats['inner_failures'] += 1
                require(status == 6 and stop == 1)
                stats['fallback_b'] += 1
                fallback, fallback_stop = run([(2008, bytes([0x61, number]) + keys[2 * (number // 4) + 1])])
                require(fallback_stop == 0 and len(fallback) == 1 and fallback[0][0] == 0)
                data = fallback[0][1]
            require(number not in blocks and len(data) == 16)
            blocks[number] = data
            next_block = number + 1
        require(stop == 1 or len(results) == len(numbers))
    require(len(blocks) == 64)
    # Card trailers mask credentials; compare/save using only the supplied map.
    for sector in range(16):
        trailer = blocks[sector * 4 + 3]
        blocks[sector * 4 + 3] = keys[2 * sector] + trailer[6:10] + keys[2 * sector + 1]
    stats['blocks'] = len(blocks)
    return b''.join(blocks[n] for n in range(64))


def profile(args, output, collector=None):
    """Optional collector retains private normalized dumps in memory, never JSON."""
    sys.path.insert(0, str(CLI))
    from chameleon_com import ChameleonCom
    from chameleon_cmd import ChameleonCMD

    uid = bytes.fromhex(args.expected_uid)
    require(len(uid) in (4, 7, 10) and 1 <= args.chunk_size <= 32)
    version = 2 if getattr(args, 'session', False) else 1
    output['protocol'] = version
    keys = load_known_keys(args.known_dump)
    private = {}

    class RecordedCom(ChameleonCom):
        def __init__(self):
            super().__init__()
            self.records = []
            self.phase_start = time.perf_counter()
        def send_cmd_sync(self, command, data=None, *a, **kw):
            started = time.perf_counter()
            response = super().send_cmd_sync(command, data, *a, **kw)
            finished = time.perf_counter()
            require(response.cmd == command)
            self.records.append({
                'index': len(self.records) + 1, 'command': int(command),
                'status': int(response.status), 'seconds': finished - started,
                'start_seconds': started - self.phase_start,
                'end_seconds': finished - self.phase_start,
                'request_payload_bytes': len(data or b''),
                'response_payload_bytes': len(response.data),
            })
            return response

    for batching in (False, True):
        name = 'batch' if batching else 'single'
        result = output[name] = {}
        # The official transport owns per-connection threads/state; never reopen it.
        com = RecordedCom()
        cmd = ChameleonCMD(com)
        original_mode, original_slot = None, None

        def run(operations):
            if batching:
                return parse_batch(com.send_cmd_sync(
                    BATCH, encode_batch(operations, version, uid if version == 2 else None),
                    timeout=5), operations, version)
            require(len(operations) == 1)
            command, data = operations[0]
            response = com.send_cmd_sync(command, data, timeout=5)
            validate_result(command, response.status, response.data)
            return [(response.status, bytes(response.data))], int(response.status != expected_status(command))

        def guard():
            cards = cmd.hf14a_scan()
            require(len(cards) == 1 and cards[0]['uid'] == uid and cards[0]['sak'] == b'\x08')

        try:
            com.open(args.port)
            original_mode = cmd.get_device_mode()
            require(type(original_mode) is bool)
            original_slot = cmd.get_active_slot()
            require(BATCH in cmd.get_device_capabilities())
            firmware = cmd.get_git_version()
            require(type(firmware) is str and firmware)
            result['firmware'] = firmware
            if 'firmware' in output:
                require(output['firmware'] == firmware)
            output['firmware'] = firmware
            if not original_mode:
                cmd.set_device_reader_mode(True)
            guard()
            for phase in ('get_device_mode', 'dump'):
                stats = result[phase] = {'inner_failures': 0, 'fallback_b': 0}
                com.records = []
                started = com.phase_start = time.perf_counter()
                try:
                    if phase == 'get_device_mode':
                        remaining = 64
                        while remaining:
                            count = min(remaining, args.chunk_size if batching else 1)
                            values, stop = run([(1002, b'')] * count)
                            require(stop == 0 and all(value == (SUCCESS, b'\x01') for value in values))
                            remaining -= count
                        stats['operations'] = 64
                    else:
                        private[name] = read_blocks(run, keys, args.chunk_size if batching else 1, stats)
                finally:
                    if com.records:
                        stats.update(summarize(com.records, time.perf_counter() - started))
                    stats['rpc_count'] = len(com.records)
            guard()
        finally:
            restored = True
            if original_mode is not None:
                try:
                    if cmd.get_device_mode() != original_mode:
                        cmd.set_device_reader_mode(original_mode)
                    require(cmd.get_device_mode() == original_mode)
                    if original_slot is not None:
                        require(cmd.get_active_slot() == original_slot)
                except BaseException:
                    restored = False
            try:
                if com.isOpen():
                    com.close()
            except BaseException:
                restored = False
            result['restored'] = restored
            require(restored)
    require(private['single'] == private['batch'])
    output['equal'] = True
    if collector is not None:
        collector.update(private)


def selfcheck():
    from tempfile import TemporaryDirectory
    from types import SimpleNamespace as NS
    from unittest.mock import patch

    def reply(ops, records, stop=0, version=1):
        body = bytes([version, len(ops), len(records), stop])
        for command, status, data in records:
            body += struct.pack('!HHH', command, status, len(data)) + data
        return NS(cmd=BATCH, status=SUCCESS, data=body)

    for command, (_, size) in COMMANDS.items():
        payload = bytes([0x60, 0]) + bytes(6) if command == 2008 else b''
        operation = [(command, payload)]
        encode_batch(operation)
        value = b'v' if size is None else bytes(size)
        assert parse_batch(reply(operation, [(command, expected_status(command), value)]), operation)[1] == 0
    for invalid in ([], [(1002, b'')] * 33, [(9999, b'')], [(2008, bytes(8))]):
        try:
            encode_batch(invalid)
        except ValueError:
            pass
        else:
            raise AssertionError('invalid request accepted')
    ops = [(1002, b''), (1002, b'')]
    valid = reply(ops, [(1002, SUCCESS, b'\x01')] * 2)
    assert parse_batch(valid, ops)[1] == 0
    malformed = [NS(cmd=1, status=SUCCESS, data=valid.data), NS(cmd=BATCH, status=1, data=valid.data)]
    malformed += [NS(cmd=BATCH, status=SUCCESS, data=valid.data[:n]) for n in range(len(valid.data))]
    malformed += [NS(cmd=BATCH, status=SUCCESS, data=valid.data + b'\x00')]
    for offset, value in ((0, 2), (1, 3), (2, 0), (3, 3), (4, 0), (7, 0)):
        body = bytearray(valid.data)
        body[offset] = value
        malformed.append(NS(cmd=BATCH, status=SUCCESS, data=bytes(body)))
    malformed += [reply(ops, [(1002, SUCCESS, b'\x01')], 1),
                  reply(ops, [(1002, 6, b'')]), reply(ops, [(1002, 0x60, b'')], 2),
                  reply(ops, [(1002, SUCCESS, b'\x02')] * 2)]
    for response in malformed:
        try:
            parse_batch(response, ops)
        except ValueError:
            pass
        else:
            raise AssertionError('malformed response accepted')

    for version in (1, 2):
        for uid_length in (4, 7, 10):
            uid = bytes(uid_length) if version == 2 else None
            request = encode_batch(ops, version, uid)
            header = bytes([version, 2]) + (bytes([uid_length]) + uid if uid is not None else b'')
            assert request == header + struct.pack('!HHHH', 1002, 0, 1002, 0)
        response = reply(ops, [(1002, SUCCESS, b'\x01')] * 2, version=version)
        assert parse_batch(response, ops, version)[1] == 0
        for bad in [response.data[:n] for n in range(len(response.data))] + [bytes([3 - version]) + response.data[1:]]:
            try:
                parse_batch(NS(cmd=BATCH, status=SUCCESS, data=bad), ops, version)
            except ValueError:
                pass
            else:
                raise AssertionError('invalid session response accepted')
    reads = [(2008, bytes([0x60, block]) + bytes(6)) for block in range(32)]
    assert len(encode_batch(reads, 2, bytes(10))) == 397
    for uid in (None, b'', bytes(3), bytes(5), bytes(11)):
        try:
            encode_batch(ops, 2, uid)
        except ValueError:
            pass
        else:
            raise AssertionError('invalid session UID accepted')

    class Com:
        scenario = 'ok'
        instances = []
        def __init__(self):
            self.mode, self.opened, self.scans, self.read = self.scenario == 'was_reader', False, 0, []
            Com.instances.append(self)
        def open(self, port): self.opened = True
        def isOpen(self): return self.opened
        def close(self): self.opened = False
        def send_cmd_sync(self, command, data=None, **kw):
            if command == BATCH:
                version = data[0]
                assert version in (1, 2)
                count, offset, operations = data[1], 2, []
                if version == 2:
                    size = data[2]
                    assert size in (4, 7, 10) and data[3:3 + size] == bytes(size)
                    offset = 3 + size
                    if self.scenario == 'old_firmware':
                        return NS(cmd=BATCH, status=0x60, data=b'')
                for _ in range(count):
                    inner, size = struct.unpack_from('!HH', data, offset)
                    offset += 4
                    operations.append((inner, data[offset:offset + size]))
                    offset += size
                assert offset == len(data)
                records = []
                for inner, payload in operations:
                    response = Com.send_cmd_sync(self, inner, payload)
                    records.append((inner, response.status, response.data))
                    if response.status != expected_status(inner):
                        break
                return reply(operations, records, int(records[-1][1] != expected_status(records[-1][0])), version)
            if command == 1002:
                return NS(cmd=command, status=SUCCESS, data=bytes([self.mode]))
            assert command == 2008 and self.mode
            kind, block = data[:2]
            assert data[2:] == bytes([(0xa0 if kind == 0x60 else 0xb0) + block // 4]) * 6
            self.read.append((block, kind))
            if self.scenario in ('fallback', 'bad_b') and block == 5:
                if kind == 0x60 or self.scenario == 'bad_b':
                    return NS(cmd=command, status=6, data=b'')
            if self.scenario == 'fallback' and block == 6 and kind == 0x61:
                return NS(cmd=command, status=6, data=b'')
            if self.scenario == 'timeout' and block == 6:
                raise TimeoutError('private payload')
            value = bytes([block]) * (15 if self.scenario == 'bad_length' else 16)
            return NS(cmd=command, status=0, data=value)
    class Cmd:
        def __init__(self, com): self.com = com
        def get_device_mode(self): return self.com.mode
        def set_device_reader_mode(self, mode): self.com.mode = mode
        def get_active_slot(self): return 3 if Com.scenario == 'slot_changed' and self.com.scans else 2
        def get_git_version(self): return 'synthetic-firmware'
        def get_device_capabilities(self): return [] if Com.scenario == 'unsupported' else [BATCH]
        def hf14a_scan(self):
            self.com.scans += 1
            bad = Com.scenario == 'wrong_uid' or (Com.scenario == 'wrong_after' and self.com.scans == 2)
            return [{'uid': bytes([1 if bad else 0]) * 4, 'sak': b'\x08'}]
    modules = {'chameleon_com': NS(ChameleonCom=Com), 'chameleon_cmd': NS(ChameleonCMD=Cmd)}
    with TemporaryDirectory() as directory, patch.dict(sys.modules, modules):
        path = Path(directory) / 'private-synthetic.bin'
        data = bytearray(1024)
        for sector in range(16):
            data[sector * 64 + 48:sector * 64 + 54] = bytes([0xa0 + sector]) * 6
            data[sector * 64 + 58:sector * 64 + 64] = bytes([0xb0 + sector]) * 6
        path.write_bytes(data)
        args = NS(port='synthetic', known_dump=str(path), expected_uid='00000000', chunk_size=4)
        for session in (False, True):
            args.session = session
            for scenario in ('ok', 'fallback', 'was_reader', 'bad_b', 'bad_length', 'timeout', 'wrong_uid', 'wrong_after', 'unsupported', 'slot_changed', 'old_firmware'):
                Com.scenario, Com.instances = scenario, []
                output, collector = {}, {}
                try:
                    profile(args, output, collector)
                except (ValueError, TimeoutError):
                    assert scenario not in ('ok', 'fallback', 'was_reader') and (scenario != 'old_firmware' or session)
                else:
                    assert (scenario in ('ok', 'fallback', 'was_reader') or (scenario == 'old_firmware' and not session)) and output['equal']
                    assert output['protocol'] == (2 if session else 1) and output['firmware'] == 'synthetic-firmware'
                    assert len(Com.instances) == 2 and collector['single'] == collector['batch']
                    for instance in Com.instances:
                        successful = [block for block, kind in instance.read if not (scenario == 'fallback' and block == 5 and kind == 0x60)]
                        assert successful == list(range(64))
                        if scenario == 'fallback':
                            assert [(n, k) for n, k in instance.read if n in (4, 5, 6, 7)] == [(4, 96), (5, 96), (5, 97), (6, 96), (7, 96)]
                    for name in ('single', 'batch'):
                        assert output[name]['dump']['fallback_b'] == int(scenario == 'fallback')
                    assert output['single']['get_device_mode']['rpc_count'] == 64
                    assert output['batch']['get_device_mode']['rpc_count'] == 16
                assert all(c.mode == (scenario == 'was_reader') and not c.opened for c in Com.instances)
                assert all(result['restored'] == (scenario != 'slot_changed')
                           for name, result in output.items() if name in ('single', 'batch'))
                encoded = json.dumps(output)
                assert all(secret not in encoded for secret in ('private payload', str(path), args.expected_uid, data.hex()))
    return {'selfcheck': 'passed'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('port', nargs='?')
    parser.add_argument('known_dump', nargs='?', help='1024-byte export containing already known sector A/B keys')
    parser.add_argument('--expected-uid')
    parser.add_argument('--chunk-size', type=int, default=4, choices=range(1, 33))
    parser.add_argument('--session', action='store_true', help='use format 2 sector sessions with expected UID')
    parser.add_argument('--selfcheck', action='store_true')
    args = parser.parse_args()
    output = {'schema_version': 1, 'chunk_size': args.chunk_size}
    target_stdout = sys.stdout
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        try:
            if args.selfcheck:
                output.update(selfcheck())
            else:
                require(args.port and args.known_dump and args.expected_uid)
                profile(args, output)
            output['ok'] = True
        except (Exception, KeyboardInterrupt) as error:
            output.update(ok=False, error=type(error).__name__)
    print(json.dumps(output, sort_keys=True), file=target_stdout, flush=True)
    return int(not output['ok'])


if __name__ == '__main__':
    raise SystemExit(main())
