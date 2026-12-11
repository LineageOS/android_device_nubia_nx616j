#!/usr/bin/env -S PYTHONPATH=../../../tools/extract-utils python3
#
# SPDX-FileCopyrightText: 2025 The LineageOS Project
# SPDX-License-Identifier: Apache-2.0
#

import struct

from extract_utils.fixups_blob import (
    blob_fixup,
    blob_fixups_user_type,
)
from extract_utils.fixups_lib import (
    lib_fixup_remove,
    lib_fixups,
    lib_fixups_user_type,
)
from extract_utils.main import (
    ExtractUtils,
    ExtractUtilsModule,
)

namespace_imports = [
    'hardware/qcom-caf/common/libqti-perfd-client',
    'hardware/qcom-caf/sdm845',
    'hardware/nubia',
    'vendor/qcom/opensource/display',
    'vendor/nubia/sdm845-common'
]


def pp_parse(data):
    # ParameterParser V1.1: 64-byte descriptors {id, name[48], ?, offset, size}
    for h in range(0x20, 0x100, 4):
        table, size, one, base = struct.unpack_from('<4I', data, h)
        if one == 1 and size and size % 64 == 0 and 0x30 <= table and table + size == base <= len(data):
            break
    else:
        raise ValueError('no ParameterParser V1.1 descriptor table')
    desc = {}
    for o in range(table, table + size, 64):
        (i,) = struct.unpack_from('<I', data, o)
        name = data[o + 4 : o + 52].split(b'\0')[0].decode()
        off, length = struct.unpack_from('<2I', data, o + 56)
        desc[i] = (name, base + off, length)
    return desc


def pp_nodes(desc, name):
    return [i for i in sorted(desc) if desc[i][0] == name]


def pp_modes(desc):
    # Sensor mode N: N-th streamConfiguration and the regSetting following it
    settings = pp_nodes(desc, 'regSetting')
    return [(c, min(s for s in settings if s > c)) for c in pp_nodes(desc, 'streamConfiguration')]


def pp_regs(data, desc, setting):
    # {register address: offset of its value}
    _, off, length = desc[setting]
    result = {}
    for k in range(length // 40):
        entry = struct.unpack_from('<10I', data, off + 4 + k * 40)
        if entry[3] not in desc or desc[entry[3]][0] != 'registerData':
            break
        result[entry[1]] = desc[entry[3]][1]
    return result


def pp_record(data, desc, config):
    # resolutionData record of the mode with this streamConfiguration
    (rid,) = pp_nodes(desc, 'resolutionData')
    _, off, length = desc[rid]
    pos = data.find(struct.pack('<I', config), off, off + length)
    while pos >= 0:
        if (pos - off) % 4 == 0 and 1 <= struct.unpack_from('<d', data, pos + 32)[0] <= 1000:
            return pos - 8
        pos = data.find(struct.pack('<I', config), pos + 1, off + length)
    raise ValueError('no resolutionData record for %d' % config)


def pp_capability(desc, config):
    # the capability node between this streamConfiguration and the next one
    nxt = min([c for c in pp_nodes(desc, 'streamConfiguration') if c > config], default=1 << 32)
    (cap,) = [i for i in pp_nodes(desc, 'capability') if config < i < nxt]
    return desc[cap][1]


PP_RECORD = {
    'streams': (4, '<I'), 'line_length': (12, '<I'), 'frame_length': (16, '<I'),
    'min_hblank': (20, '<I'), 'min_vblank': (24, '<I'), 'pixel_clock': (28, '<I'),
    'hbin': (32, '<I'), 'vbin': (36, '<I'), 'fps': (40, '<d'),
}
PP_STREAM = {'x': 8, 'y': 12, 'width': 16, 'height': 20}


def pp_apply(data, ops):
    desc = pp_parse(data)
    modes = pp_modes(desc)

    def regs(mode):
        return pp_regs(data, desc, modes[mode][1])

    def record(mode):
        return pp_record(data, desc, modes[mode][0])

    def copy(dst, src, size):
        data[dst : dst + size] = data[src : src + size]

    def copy_pattern(src, dst):
        # PDBlockPattern {.., .., coordinates id, ..}: values only, keep the ids
        s_off, d_off = desc[src][1], desc[dst][1]
        for k in (0, 1, 3, 4, 5, 6):
            copy(d_off + 4 * k, s_off + 4 * k, 4)
        s_c, d_c = (struct.unpack_from('<I', data, o + 8)[0] for o in (s_off, d_off))
        copy(desc[d_c][1], desc[s_c][1], desc[d_c][2])

    for op, dst, *args in ops:
        if op == 'expect':
            (values,) = args
            for field, value in values.items():
                if field in PP_RECORD:
                    pos, fmt = PP_RECORD[field]
                    assert struct.unpack_from(fmt, data, record(dst) + pos)[0] == value, (dst, field)
                else:
                    off = desc[modes[dst][0]][1] + PP_STREAM[field]
                    assert struct.unpack_from('<I', data, off)[0] == value, (dst, field)
        elif op == 'copy_mode':
            # registers, timing and stream configuration of another mode
            (src,) = args
            d_regs, s_regs = regs(dst), regs(src)
            assert set(d_regs) == set(s_regs)
            for addr, off in s_regs.items():
                copy(d_regs[addr], off, 4)
            copy(record(dst) + 12, record(src) + 12, 36)
            (_, d_off, d_len), (_, s_off, s_len) = desc[modes[dst][0]], desc[modes[src][0]]
            assert d_len == s_len
            copy(d_off, s_off, d_len)
        elif op == 'regs_from':
            # register values of another mode, all registers or only these
            src, addrs = args
            d_regs, s_regs = regs(dst), regs(src)
            for addr in d_regs if addrs is None else addrs:
                if addr in d_regs and addr in s_regs:
                    copy(d_regs[addr], s_regs[addr], 4)
                else:
                    assert addrs is not None, addr
        elif op in ('regs', 'regs16'):
            (values,) = args
            d_regs = regs(dst)
            for addr, value in values.items():
                if op == 'regs':
                    struct.pack_into('<I', data, d_regs[addr], value)
                else:
                    struct.pack_into('<I', data, d_regs[addr], value >> 8)
                    struct.pack_into('<I', data, d_regs[addr + 1], value & 0xFF)
        elif op == 'stream':
            # entry of the stream configuration: 0 image, 1 PDAF
            index, values = args
            off = desc[modes[dst][0]][1] + 32 * index
            for field, value in values.items():
                struct.pack_into('<I', data, off + PP_STREAM[field], value)
        elif op == 'stream_copy':
            index, src = args
            copy(desc[modes[dst][0]][1] + 32 * index, desc[modes[src][0]][1] + 32 * index, 32)
        elif op == 'record':
            (values,) = args
            for field, value in values.items():
                pos, fmt = PP_RECORD[field]
                struct.pack_into(fmt, data, record(dst) + pos, value)
        elif op == 'capability':
            # 0 normal, 1 high speed (kept out of normal sensor mode selection)
            (value,) = args
            struct.pack_into('<I', data, pp_capability(desc, modes[dst][0]), value)
        elif op == 'pd_copy':
            # PDAF pattern of another mode, in place: the per mode entries refer to
            # pattern nodes by id, and the parser rejects moved references
            src, width_blocks = args
            for name, size in (('PDSensorNativePatternInfo', 40), ('PDBufferBlockPatternInfo', 16)):
                (table,) = pp_nodes(desc, name)
                s_ent, d_ent = desc[table][1] + src * size, desc[table][1] + dst * size
                pattern = struct.unpack_from('<I', data, d_ent + 12)[0]
                copy_pattern(struct.unpack_from('<I', data, s_ent + 12)[0], pattern)
                copy(d_ent, s_ent, size)
                struct.pack_into('<I', data, d_ent + 12, pattern)
            (table,) = pp_nodes(desc, 'PDSensorNativePatternInfo')
            struct.pack_into('<I', data, desc[table][1] + dst * 40, width_blocks)
        else:
            raise ValueError(op)


def blob_fixup_imx519_1080p60(ctx, file, file_path, *args, **kwargs):
    # Modes 4 and 5 (1936x1090@30/60, 2x2 binned) become a non-binned
    # 3840x2160@60 crop from the sensor center, so 1080p video is scaled down from
    # full resolution pixels. Rows come from the 4096x2160 mode 3, the PLL and the
    # 5984 Mbps CSI rate from the full size mode 0.
    #
    # Mode 8 (2328x1746@30, 2x2 binned, picked for the 4:3 preview CameraX adds to
    # 720p and 480p video) runs at 60 fps: the VT clock of the 120 fps binned mode 6
    # and twice the CSI rate (5832 Mbps).
    with open(file_path, 'rb') as f:
        data = bytearray(f.read())
    pp_apply(data, [
        ('expect', 5, {'width': 1936, 'height': 1090, 'fps': 60.0}),
        ('regs_from', 5, 3, None),
        ('regs_from', 5, 0, (0x0301, 0x0303, 0x0305, 0x0306, 0x0307, 0x0309, 0x030B, 0x030D, 0x030E, 0x030F, 0x0310, 0x0820, 0x0821, 0x0822, 0x0823)),
        ('regs16', 5, {0x0340: 2299, 0x0342: 9600, 0x040C: 3840, 0x040E: 2160, 0x034C: 3840, 0x034E: 2160, 0x0344: 408, 0x0348: 4247, 0x0408: 0}),
        ('stream', 5, 0, {'width': 3840, 'height': 2160}),
        ('record', 5, {'streams': 1, 'line_length': 9600, 'frame_length': 2299, 'min_vblank': 129, 'pixel_clock': 598400000, 'hbin': 1, 'vbin': 1, 'fps': 60.0}),
        ('expect', 4, {'width': 1936, 'height': 1090, 'fps': 30.0}),
        ('regs_from', 4, 3, None),
        ('regs_from', 4, 0, (0x0301, 0x0303, 0x0305, 0x0306, 0x0307, 0x0309, 0x030B, 0x030D, 0x030E, 0x030F, 0x0310, 0x0820, 0x0821, 0x0822, 0x0823)),
        ('regs16', 4, {0x0340: 2299, 0x0342: 9600, 0x040C: 3840, 0x040E: 2160, 0x034C: 3840, 0x034E: 2160, 0x0344: 408, 0x0348: 4247, 0x0408: 0}),
        ('stream', 4, 0, {'width': 3840, 'height': 2160}),
        ('record', 4, {'streams': 1, 'line_length': 9600, 'frame_length': 2299, 'min_vblank': 129, 'pixel_clock': 598400000, 'hbin': 1, 'vbin': 1, 'fps': 60.0}),
        ('expect', 8, {'width': 2328, 'height': 1746, 'fps': 30.0}),
        ('regs', 8, {0x0303: 0x02, 0x030B: 0x01}),
        ('regs16', 8, {0x0820: 5832}),
        ('record', 8, {'pixel_clock': 583200000, 'fps': 60.0}),
    ])
    with open(file_path, 'wb') as f:
        f.write(data)


blob_fixups: blob_fixups_user_type = {
    'vendor/lib/hw/audio.primary.sdm845.so': blob_fixup()
        .add_needed('libprocessgroup.so'),
    'vendor/lib64/libgoodixhwfingerprint.so': blob_fixup()
        .remove_needed('libkeymaster_messages.so')
        .remove_needed('libsoftkeymasterdevice.so'),
    ('vendor/lib64/vendor.goodix.hardware.fingerprintextension@1.0.so',  'vendor/lib64/vendor.goodix.hardware.biometrics.fingerprint@2.1.so') : blob_fixup()
        .replace_needed('libhidlbase.so', 'libhidlbase-v32.so'),
    'vendor/lib/camera/components/com.nubia.node.realtimeaicamera.so': blob_fixup()
        .add_needed('libcutils.so'),
    'vendor/etc/camera/camxoverridesettings.txt': blob_fixup()
        .regex_replace(r'\n?\Z', '\nmaxNonHfrFps=60\n'),
    'vendor/lib/camera/com.qti.sensormodule.nubia_imx519.bin': blob_fixup()
        .call(blob_fixup_imx519_1080p60, need_tmp_dir=False),
    'vendor/lib/hw/com.qti.chi.override.so': blob_fixup()
        # FindBestSensorMode: accept modes at least as fast as requested,
        # faster ones only up to 2160 wide (4K keeps the 30 fps mode)
        .sig_replace('09 99 07 EB C7 00 D6 ED 06 0B 00 24 01 EB C0 00 B7 EE E0 1B 90 ED 0E 0A B8 EE 40 0A 30 EE 41 0A B0 EE C0 0A B4 EE C8 0A F1 EE 10 FA B8 BF 01 24 00 2C 40 F0 DE 80 84 E1',
                     '09 99 07 EB C7 00 D6 ED 06 0B 01 EB C0 00 BC EE 60 1B 11 EE 10 2A 83 6B 00 24 93 42 05 D3 03 D0 30 68 B0 F5 07 6F 00 D8 01 24 00 2C 40 F0 E1 80 00 F0 87 B9 00 BF 00 BF')
        # and only modes within 0.22 of the requested aspect ratio, CameraX pairs
        # 1080p video with a 1600x1200 preview
        .sig_replace('9F ED 10 9A 9F ED 10 BA B2 EE 04 AA B6 EE 00 8A',
                     '9F ED 10 9A 9F ED 10 BA B4 EE 0C AA B6 EE 00 8A'),
}  # fmt: skip

module = ExtractUtilsModule(
    'nx616j',
    'nubia',
    blob_fixups=blob_fixups,
    lib_fixups=lib_fixups,
    namespace_imports=namespace_imports,
)

if __name__ == '__main__':
    utils = ExtractUtils.device_with_common(module, 'sdm845-common', module.vendor)
    utils.run()
