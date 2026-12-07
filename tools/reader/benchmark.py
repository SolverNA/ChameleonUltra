#!/usr/bin/env python3
"""Profile existing read-only 2012 batches; keep card and dictionary data private."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import struct
import sys
import time

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[2]
CLI = REPO / 'software/script'
STATS_CMD = 2290
TICK_HZ = 16384
FIELDS = (
    'schema_version valid batch_id tick_hz batch_status input_keys unique_keys '
    'total_ticks scan_count scan_ticks fast_select_count fast_select_ticks '
    'auth_count auth_ticks cleanup_count cleanup_ticks trailer_read_count '
    'trailer_read_ticks recovery_count recovery_ticks auth_ok auth_fail '
    'halt_count select_failures'
).split()
PHASES = ('scan', 'fast_select', 'auth', 'cleanup', 'trailer_read', 'recovery')
COUNT_FIELDS = [name for name in FIELDS if name.endswith('_count')] + [
    'input_keys', 'unique_keys', 'auth_ok', 'auth_fail', 'halt_count', 'select_failures']


def require(condition):
    if not condition:
        raise ValueError('invalid profile or device response')


def parse_stats(data, previous_id=None, status=None, input_keys=None):
    require(len(data) == 96)
    stats = dict(zip(FIELDS, struct.unpack('!24I', data)))
    require(stats['schema_version'] == 1 and stats['tick_hz'] == TICK_HZ)
    require(stats['valid'] in (0, 1))
    if previous_id is not None:
        require(stats['valid'] == 1)
        require(stats['batch_id'] == (previous_id + 1) & 0xffffffff)
        require(stats['batch_status'] in (0, 1) and stats['batch_status'] == status)
        require(stats['input_keys'] == input_keys)
        require(1 <= stats['unique_keys'] <= input_keys)
        require(sum(stats[p + '_ticks'] for p in PHASES) <= stats['total_ticks'])
    return stats


def merge_found(mask, sector_keys, response):
    require(response['status'] in (0, 1))
    require('found' in response and 'sectorKeys' in response)
    found, keys = response['found'], response['sectorKeys']
    require(len(found) == 10)
    require(all(found[i] == 0 for i in range(4, 10)))
    indices = {i for i in range(32) if found[i // 8] & (0x80 >> (i % 8))}
    require(set(keys) == indices and all(len(key) == 6 for key in keys.values()))
    for i in range(10):
        mask[i] |= found[i]
    sector_keys.update(keys)


def self_check():
    stats = dict.fromkeys(FIELDS, 0)
    stats.update(schema_version=1, valid=1, batch_id=0, tick_hz=TICK_HZ,
                 input_keys=2, unique_keys=2, total_ticks=12, auth_ticks=10)
    packed = struct.pack('!24I', *(stats[name] for name in FIELDS))
    assert parse_stats(packed, 0xffffffff, 0, 2)['auth_ticks'] == 10
    baseline = stats | {'valid': 0}
    assert parse_stats(struct.pack('!24I', *(baseline[n] for n in FIELDS)))['valid'] == 0
    for change in ({'schema_version': 2}, {'valid': 0}, {'batch_id': 3},
                   {'tick_hz': 32768}, {'batch_status': 1}, {'input_keys': 3},
                   {'unique_keys': 3}, {'scan_ticks': 4}):
        bad = stats | change
        try:
            parse_stats(struct.pack('!24I', *(bad[n] for n in FIELDS)),
                        0xffffffff, 0, 2)
        except ValueError:
            continue
        raise AssertionError('invalid profile accepted')
    for bad in (packed[:-1], packed + b'\x00'):
        try:
            parse_stats(bad)
        except ValueError:
            continue
        raise AssertionError('invalid length accepted')
    mask, keys = bytearray.fromhex('00000000ffffffffffff'), {}
    merge_found(mask, keys, {'status': 0, 'found': b'\x80' + bytes(9),
                             'sectorKeys': {0: bytes(6)}})
    assert mask[0] == 0x80 and len(keys) == 1
    merge_found(mask, keys, {'status': 0, 'found': b'\x40' + bytes(9),
                             'sectorKeys': {1: bytes(6)}})
    assert mask[0] == 0xc0 and len(keys) == 2
    for bad in (
        {'status': 0, 'found': bytes(9), 'sectorKeys': {}},
        {'status': 0, 'found': bytes(4) + b'\x80' + bytes(5), 'sectorKeys': {}},
        {'status': 0, 'found': b'\x80' + bytes(9), 'sectorKeys': {}},
        {'status': 0, 'found': b'\x80' + bytes(9), 'sectorKeys': {0: bytes(5)}},
    ):
        try:
            merge_found(bytearray(10), {}, bad)
        except ValueError:
            continue
        raise AssertionError('invalid found-key response accepted')
    check_runtime()
    return {'selfcheck': 'passed'}


def check_runtime():
    from tempfile import TemporaryDirectory
    from types import SimpleNamespace
    from unittest.mock import patch

    class Com:
        opened = False
        def open(self, port):
            self.opened = True
        def isOpen(self):
            return self.opened
        def close(self):
            self.opened = False
        def send_cmd_sync(self, command):
            require(command == STATS_CMD)
            stats = dict.fromkeys(FIELDS, 0)
            stats.update(schema_version=1, tick_hz=TICK_HZ)
            return SimpleNamespace(status=0x68, data=struct.pack(
                '!24I', *(stats[name] for name in FIELDS)))

    class Cmd:
        def __init__(self, com):
            self.com, self.mode, self.slot = com, False, 2
        def get_device_mode(self):
            return self.mode
        def get_active_slot(self):
            return self.slot
        def set_active_slot(self, slot):
            self.slot = slot
        def set_device_reader_mode(self, mode):
            self.mode = mode
        def get_git_version(self):
            return 'test-firmware'
        def get_device_capabilities(self):
            return [2012, STATS_CMD]
        def hf14a_scan(self):
            # Abort after changing runtime mode; exceptions must never print payloads.
            self.slot = 3
            raise ValueError('private payload must stay private')

    com = Com()
    cmd = Cmd(com)
    modules = {
        'chameleon_com': SimpleNamespace(ChameleonCom=lambda: com),
        'chameleon_cmd': SimpleNamespace(ChameleonCMD=lambda _: cmd),
        'chameleon_enum': SimpleNamespace(
            SlotNumber=SimpleNamespace(from_fw=lambda slot: slot),
            Status=SimpleNamespace(SUCCESS=0x68, HF_TAG_OK=0)),
        'chameleon_cli_unit': SimpleNamespace(
            load_dic_file=lambda file, keys: keys.add(bytes(6))),
    }
    with TemporaryDirectory() as directory:
        dictionary = Path(directory) / 'synthetic-dictionary'
        dictionary.touch()
        args = SimpleNamespace(port='synthetic-port', dictionary=str(dictionary),
                               expected_uid='00000000', chunk_size=20, runs=1)
        output = {}
        with patch.dict(sys.modules, modules):
            try:
                profile(args, output)
            except ValueError:
                pass
            else:
                raise AssertionError('runtime failure not propagated')
        assert output['restored'] and not cmd.mode and cmd.slot == 2 and not com.opened


def profile(args, output):
    sys.path.insert(0, str(CLI))
    from chameleon_com import ChameleonCom
    from chameleon_cmd import ChameleonCMD
    from chameleon_enum import SlotNumber, Status
    from chameleon_cli_unit import load_dic_file

    expected_uid = bytes.fromhex(args.expected_uid)
    require(len(expected_uid) in (4, 7, 10))
    keys = set()
    with Path(args.dictionary).open() as dictionary:
        load_dic_file(dictionary, keys)
    require(keys and all(len(key) == 6 for key in keys))
    keys = list(keys)
    com = ChameleonCom()
    cmd = ChameleonCMD(com)
    original_mode = original_slot = None

    def read_stats(previous_id=None, status=None, input_keys=None):
        started = time.perf_counter()
        response = com.send_cmd_sync(STATS_CMD)
        seconds = time.perf_counter() - started
        require(response.status == Status.SUCCESS)
        return parse_stats(response.data, previous_id, status, input_keys), seconds

    def guard_uid():
        cards = cmd.hf14a_scan()
        require(len(cards) == 1 and cards[0]['uid'] == expected_uid)
        require(cards[0]['sak'] == b'\x08')

    try:
        com.open(args.port)
        original_mode = cmd.get_device_mode()
        original_slot = cmd.get_active_slot()
        require(type(original_mode) is bool and original_slot in range(8))
        output.update(firmware=cmd.get_git_version(), dictionary_keys=len(keys),
                      chunk_size=args.chunk_size, runs=[])
        require({2012, STATS_CMD} <= set(cmd.get_device_capabilities()))
        if not original_mode:
            cmd.set_device_reader_mode(True)
        baseline, seconds = read_stats()
        previous_id = baseline['batch_id']
        output['baseline_stats_get_seconds'] = seconds
        for _ in range(args.runs):
            guard_uid()
            mask = bytearray.fromhex('00000000ffffffffffff')
            sector_keys, totals = {}, dict.fromkeys(FIELDS, 0)
            wall_batch = stats_get = 0.0
            batches = 0
            for first in range(0, len(keys), args.chunk_size):
                if all(value == 255 for value in mask):
                    break
                chunk = keys[first:first + args.chunk_size]
                started = time.perf_counter()
                response = cmd.mf1_check_keys_of_sectors(mask, chunk)
                wall_batch += time.perf_counter() - started
                # GET stays outside the timed batch command and never mutates its ID.
                stats, seconds = read_stats(previous_id, response['status'], len(chunk))
                previous_id = stats['batch_id']
                stats_get += seconds
                batches += 1
                for name in FIELDS:
                    totals[name] += stats[name]
                merge_found(mask, sector_keys, response)
                require(response['status'] == Status.HF_TAG_OK)
            guard_uid()
            phases = {name: totals[name + '_ticks'] / TICK_HZ for name in PHASES}
            output['runs'].append({
                'count_found': len(sector_keys), 'complete': len(sector_keys) == 32,
                'batches': batches,
                'wall_batch_seconds': wall_batch, 'stats_get_seconds': stats_get,
                'rf_total_seconds': totals['total_ticks'] / TICK_HZ,
                'phase_seconds': phases,
                'unattributed_seconds': (totals['total_ticks'] - sum(
                    totals[name + '_ticks'] for name in PHASES)) / TICK_HZ,
                'counts': {name: totals[name] for name in COUNT_FIELDS},
            })
            require(output['runs'][-1]['complete'])
    finally:
        restore_errors = []
        if original_slot is not None:
            try:
                if cmd.get_active_slot() != original_slot:
                    cmd.set_active_slot(SlotNumber.from_fw(original_slot))
                require(cmd.get_active_slot() == original_slot)
            except BaseException:
                restore_errors.append('active_slot')
        if original_mode is not None:
            try:
                if cmd.get_device_mode() != original_mode:
                    cmd.set_device_reader_mode(original_mode)
                require(cmd.get_device_mode() == original_mode)
            except BaseException:
                restore_errors.append('reader_mode')
        if com.isOpen():
            com.close()
        output['restored'] = not restore_errors
        if restore_errors:
            output['restore_failed'] = restore_errors
            raise RuntimeError('state restoration failed')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('port', nargs='?')
    parser.add_argument('dictionary', nargs='?')
    parser.add_argument('--expected-uid')
    parser.add_argument('--chunk-size', type=int, default=20)
    parser.add_argument('--runs', type=int, default=3)
    parser.add_argument('--selfcheck', action='store_true',
                        help='validate parsing and runtime restoration without a device')
    args = parser.parse_args()
    output = {'schema_version': 1, 'tick_hz': TICK_HZ,
              'hash_seed': os.environ.get('PYTHONHASHSEED', 'random')}
    target_stdout = sys.stdout
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        try:
            if args.selfcheck:
                output.update(self_check())
            else:
                require(args.port and args.dictionary and args.expected_uid)
                require(1 <= args.chunk_size <= 83 and args.runs > 0)
                profile(args, output)
            output['ok'] = True
        except (Exception, KeyboardInterrupt) as error:
            # Exception messages from the CLI can contain private payloads.
            output.update(ok=False, error=type(error).__name__)
    print(json.dumps(output, sort_keys=True), file=target_stdout, flush=True)
    return int(not output['ok'])


if __name__ == '__main__':
    raise SystemExit(main())
