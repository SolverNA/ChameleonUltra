#!/usr/bin/env python3
"""Compare GET and Classic 1K reads using credentials already supplied in a dump."""
import argparse
import contextlib
import io
import json
from pathlib import Path
import statistics
import sys
import time

sys.dont_write_bytecode = True
from benchmark import CLI, require


def load_known_keys(path):
    data = Path(path).read_bytes()
    require(len(data) == 1024)
    return {sector * 2 + kind: data[sector * 64 + offset:sector * 64 + offset + 6]
            for sector in range(16) for kind, offset in ((0, 48), (1, 58))}


def summarize(records, wall):
    require(records)
    seconds = [r['seconds'] for r in records]
    return {
        'calls': len(records), 'wall_seconds': wall, 'rpc_total_seconds': sum(seconds),
        'min_seconds': min(seconds), 'median_seconds': statistics.median(seconds),
        'max_seconds': max(seconds),
        'request_payload_bytes': sum(r['request_payload_bytes'] for r in records),
        'response_payload_bytes': sum(r['response_payload_bytes'] for r in records),
        'rpc': records.copy(),
    }


def profile(args, output):
    sys.path.insert(0, str(CLI))
    from chameleon_com import ChameleonCom
    from chameleon_cmd import ChameleonCMD
    from chameleon_enum import Command, MfcKeyType, Status
    from chameleon_utils import UnexpectedResponseError

    class RecordedCom(ChameleonCom):
        def __init__(self):
            super().__init__()
            self.records, self.last_response = [], None
            self.phase_start = time.perf_counter()
        def send_cmd_sync(self, command, data=None, *a, **kw):
            self.last_response = None
            started = time.perf_counter()
            response = super().send_cmd_sync(command, data, *a, **kw)
            finished = time.perf_counter()
            elapsed = finished - started
            self.last_response = response
            require(response.cmd == command)
            self.records.append({
                'index': len(self.records) + 1, 'command': int(command),
                'status': int(response.status), 'seconds': elapsed,
                'start_seconds': started - self.phase_start,
                'end_seconds': finished - self.phase_start,
                'request_payload_bytes': len(data or b''),
                'response_payload_bytes': len(response.data),
            })
            return response

    uid = bytes.fromhex(args.expected_uid)
    require(len(uid) in (4, 7, 10))
    sector_keys = load_known_keys(args.known_dump)
    com = RecordedCom()
    cmd = ChameleonCMD(com)
    original_mode = None

    def guard_uid():
        cards = cmd.hf14a_scan()
        require(len(cards) == 1 and cards[0]['uid'] == uid and cards[0]['sak'] == b'\x08')

    def get_test(name, command, call, valid):
        com.records = []
        started = com.phase_start = time.perf_counter()
        for _ in range(args.samples):
            result = call()
            response = com.last_response
            require(response.cmd == command and response.status == Status.SUCCESS)
            require(valid(result, response.data))
        output[name] = summarize(com.records, time.perf_counter() - started)

    def read_attempt(block, kind, key):
        try:
            data = cmd.mf1_read_one_block(block, kind, key)
        except UnexpectedResponseError:
            response = com.last_response
            require(response is not None and response.cmd == Command.MF1_READ_ONE_BLOCK
                    and response.status != Status.HF_TAG_OK)
            return False
        response = com.last_response
        require(response.cmd == Command.MF1_READ_ONE_BLOCK and response.status == Status.HF_TAG_OK)
        require(len(data) == 16 and data == response.data)
        return True

    try:
        com.open(args.port)
        original_mode = cmd.get_device_mode()
        require(type(original_mode) is bool)
        firmware = cmd.get_git_version()
        require(type(firmware) is str and firmware)
        output['firmware'] = firmware
        require({Command.GET_DEVICE_MODE, Command.GET_GIT_VERSION, Command.MF1_READ_ONE_BLOCK}
                <= set(cmd.get_device_capabilities()))
        get_test('get_device_mode', Command.GET_DEVICE_MODE, cmd.get_device_mode,
                 lambda value, data: type(value) is bool and data in (b'\x00', b'\x01'))
        get_test('get_git_version', Command.GET_GIT_VERSION, cmd.get_git_version,
                 lambda value, data: value == firmware and data == firmware.encode('utf-8'))
        if not original_mode:
            cmd.set_device_reader_mode(True)
        guard_uid()
        output['known_key_pairs'] = len(sector_keys)
        com.records = []
        dump = output['dump'] = {'blocks': 0, 'failed_a': 0, 'fallback_b': 0}
        started = com.phase_start = time.perf_counter()
        try:
            for block in range(64):
                if not read_attempt(block, MfcKeyType.A, sector_keys[2 * (block // 4)]):
                    dump['failed_a'] += 1
                    dump['fallback_b'] += 1
                    require(read_attempt(block, MfcKeyType.B, sector_keys[2 * (block // 4) + 1]))
                dump['blocks'] += 1
        finally:
            if com.records:
                dump.update(summarize(com.records, time.perf_counter() - started))
            dump['read_rpc'] = len(com.records)
            dump['read_rpc_hf_tag_ok'] = sum(r['status'] == Status.HF_TAG_OK for r in com.records)
            dump['read_rpc_failures'] = len(com.records) - dump['read_rpc_hf_tag_ok']
        require(dump['blocks'] == 64)
        guard_uid()
    finally:
        restored = True
        if original_mode is not None:
            try:
                if cmd.get_device_mode() != original_mode:
                    cmd.set_device_reader_mode(original_mode)
                require(cmd.get_device_mode() == original_mode)
            except BaseException:
                restored = False
        try:
            if com.isOpen():
                com.close()
        except BaseException:
            restored = False
        output['restored'] = restored
        require(restored)


def selfcheck():
    from tempfile import TemporaryDirectory
    from types import SimpleNamespace as NS
    from unittest.mock import patch

    C = NS(GET_DEVICE_MODE=1002, GET_GIT_VERSION=1017, MF1_READ_ONE_BLOCK=2008)
    S = NS(SUCCESS=0x68, HF_TAG_OK=0)
    class Unexpected(Exception):
        pass
    class Com:
        scenario = 'ok'
        def __init__(self):
            Com.instance = self
            self.mode, self.opened, self.scans = self.scenario == 'was_reader', False, 0
        def open(self, port):
            self.opened = True
        def isOpen(self):
            return self.opened
        def close(self):
            self.opened = False
        def send_cmd_sync(self, command, data=None):
            status = S.SUCCESS
            if command == C.GET_DEVICE_MODE:
                body = bytes([self.mode])
            elif command == C.GET_GIT_VERSION:
                body = b'synthetic-firmware'
                if self.scenario == 'bad_get': status = 1
            else:
                assert command == C.MF1_READ_ONE_BLOCK and self.mode
                kind, block = data[:2]
                assert data[2:] == bytes([(0xa0 if kind == 0x60 else 0xb0) + block // 4]) * 6
                body, status = bytes(16), 0
                if block == 7 and self.scenario in ('fallback', 'bad_b'):
                    if kind == 0x60 or self.scenario == 'bad_b': status = 6
                if self.scenario == 'bad_len': body = bytes(15)
            return NS(cmd=command, status=status, data=body)
    class Cmd:
        def __init__(self, com): self.com = com
        def get_device_mode(self):
            return bool(self.com.send_cmd_sync(C.GET_DEVICE_MODE).data[0])
        def get_git_version(self):
            return self.com.send_cmd_sync(C.GET_GIT_VERSION).data.decode()
        def get_device_capabilities(self): return [1002, 1017, 2008]
        def set_device_reader_mode(self, mode): self.com.mode = mode
        def hf14a_scan(self):
            self.com.scans += 1
            bad = self.com.scenario == 'bad_uid' or (self.com.scenario == 'bad_uid_after' and self.com.scans == 2)
            return [{'uid': bytes([1 if bad else 0]) * 4, 'sak': b'\x08'}]
        def mf1_read_one_block(self, block, kind, key):
            response = self.com.send_cmd_sync(C.MF1_READ_ONE_BLOCK, bytes([kind, block]) + key)
            if response.status != 0: raise Unexpected('private payload')
            return response.data
    modules = {
        'chameleon_com': NS(ChameleonCom=Com), 'chameleon_cmd': NS(ChameleonCMD=Cmd),
        'chameleon_enum': NS(Command=C, MfcKeyType=NS(A=0x60, B=0x61), Status=S),
        'chameleon_utils': NS(UnexpectedResponseError=Unexpected),
    }
    with TemporaryDirectory() as directory, patch.dict(sys.modules, modules):
        reference = Path(directory) / 'synthetic-reference.bin'
        data = bytearray(1024)
        for sector in range(16):
            data[sector * 64 + 48:sector * 64 + 54] = bytes([0xa0 + sector]) * 6
            data[sector * 64 + 58:sector * 64 + 64] = bytes([0xb0 + sector]) * 6
        reference.write_bytes(data)
        known = load_known_keys(reference)
        assert len(known) == 32 and known[0] == bytes([0xa0]) * 6 and known[31] == bytes([0xbf]) * 6
        reference.write_bytes(data[:-1])
        try:
            load_known_keys(reference)
        except ValueError:
            pass
        else:
            raise AssertionError('invalid reference accepted')
        reference.write_bytes(data)
        args = NS(port='synthetic-port', known_dump=str(reference), expected_uid='00000000', samples=2)
        for scenario in ('ok', 'fallback', 'was_reader', 'bad_b', 'bad_len', 'bad_get', 'bad_uid', 'bad_uid_after'):
            Com.scenario = scenario
            output = {}
            try:
                profile(args, output)
            except ValueError:
                assert scenario not in ('ok', 'fallback', 'was_reader')
            else:
                assert scenario in ('ok', 'fallback', 'was_reader')
                assert output['dump']['blocks'] == 64
                fallback = int(scenario == 'fallback')
                assert output['dump']['read_rpc'] == 64 + fallback
                assert output['dump']['failed_a'] == output['dump']['fallback_b'] == fallback
                assert output['dump']['read_rpc_failures'] == fallback
                assert output['dump']['read_rpc_hf_tag_ok'] == 64
                for name in ('get_device_mode', 'get_git_version', 'dump'):
                    result = output[name]
                    assert result['calls'] == len(result['rpc'])
                    assert all(r['command'] == {'get_device_mode': 1002, 'get_git_version': 1017, 'dump': 2008}[name] for r in result['rpc'])
                    assert all(r['start_seconds'] <= r['end_seconds'] for r in result['rpc'])
                assert output['get_device_mode']['response_payload_bytes'] == 2
                assert output['get_device_mode']['calls'] == output['get_git_version']['calls'] == 2
            assert output['restored'] and Com.instance.mode == (scenario == 'was_reader') and not Com.instance.opened
            assert not any(key in json.dumps(output) for key in ('private payload', 'synthetic-reference', '00000000'))
    return {'selfcheck': 'passed'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('port', nargs='?')
    parser.add_argument('known_dump', nargs='?', help='exported 1024-byte Classic 1K dump with already known A/B keys')
    parser.add_argument('--expected-uid')
    parser.add_argument('--samples', type=int, default=64, help='GET samples; dump always reads 64 blocks')
    parser.add_argument('--selfcheck', action='store_true')
    args = parser.parse_args()
    output = {'schema_version': 1}
    target_stdout = sys.stdout
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        try:
            if args.selfcheck:
                output.update(selfcheck())
            else:
                require(args.port and args.known_dump and args.expected_uid and args.samples > 0)
                profile(args, output)
            output['ok'] = True
        except (Exception, KeyboardInterrupt) as error:
            output.update(ok=False, error=type(error).__name__)
    print(json.dumps(output, sort_keys=True), file=target_stdout, flush=True)
    return int(not output['ok'])


if __name__ == '__main__':
    raise SystemExit(main())
