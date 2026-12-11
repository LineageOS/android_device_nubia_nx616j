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
    # ParameterParser binary: 64-byte descriptors {id, name[48], ?, offset, size}.
    # Nubia modules carry two tables, the module one comes first.
    tables = []
    for name in (b'cameraModuleData', b'sensorDriverData'):
        table = data.find(name) - 4
        header = data.find(struct.pack('<I', table), 0x20, 0x100) if table > 0 else -1
        if header > 0:
            tables.append((table, header))
    table, header = min(tables)
    size, _, base, _ = struct.unpack_from('<4I', data, header + 4)
    desc = {}
    for o in range(table, table + size, 64):
        (i,) = struct.unpack_from('<I', data, o)
        name = data[o + 4 : o + 52].split(b'\0')[0].decode()
        off, length = struct.unpack_from('<2I', data, o + 56)
        desc[i] = (name, base + off, length)
    return desc


def pp_modes(desc):
    # Sensor mode N: N-th streamConfiguration and the regSetting following it
    ids = sorted(desc)
    configs = [i for i in ids if desc[i][0] == 'streamConfiguration']
    settings = [i for i in ids if desc[i][0] == 'regSetting']
    return [(c, min(s for s in settings if s > c)) for c in configs]


def pp_regs(data, desc, setting):
    # {register address: offset of its value}
    _, off, length = desc[setting]
    result = {}
    for k in range(length // 40):
        entry = struct.unpack_from('<10I', data, off + 4 + k * 40)
        result[entry[1]] = desc[entry[3]][1]
    return result


def pp_resolution(data, line_length, frame_length, pixel_clock, frame_rate):
    # Offset of the resolutionData record with these timings
    found = []
    i = data.find(struct.pack('<2I', line_length, frame_length))
    while i > 0:
        rec = i - 12
        if (
            struct.unpack_from('<I', data, rec + 28)[0] == pixel_clock
            and struct.unpack_from('<d', data, rec + 40)[0] == frame_rate
        ):
            found.append(rec)
        i = data.find(struct.pack('<2I', line_length, frame_length), i + 1)
    assert len(found) == 1, found
    return found[0]


def blob_fixup_imx519_1080p60(ctx, file, file_path, *args, **kwargs):
    with open(file_path, 'rb') as f:
        data = bytearray(f.read())
    desc = pp_parse(data)
    modes = pp_modes(desc)

    def values(mode):
        regs = pp_regs(data, desc, modes[mode][1])
        return {a: struct.unpack_from('<I', data, o)[0] for a, o in regs.items()}

    # Modes 4 and 5 (1936x1090@30/60, 2x2 binned) become a non-binned
    # 3840x2160@60 crop from the sensor center, so 1080p video is scaled
    # down from full resolution pixels. Rows come from the 4096x2160 mode 3,
    # the PLL and the 5984 Mbps CSI rate from the full size mode 0.
    full, uhd = values(0), values(3)
    pll = (0x0301, 0x0303, 0x0305, 0x0306, 0x0307, 0x0309, 0x030B, 0x030D, 0x030E,
           0x030F, 0x0310, 0x0820, 0x0821, 0x0822, 0x0823)
    width, height, x0 = 3840, 2160, (4656 - 3840) // 2
    line_length, frame_length = 9600, 2299
    value = {a: (full[a] if a in pll else uhd[a]) for a in uhd}
    for addr, v in {
        0x0340: frame_length, 0x0342: line_length, 0x0344: x0, 0x0348: x0 + width - 1,
        0x0408: 0, 0x040C: width, 0x040E: height, 0x034C: width, 0x034E: height,
    }.items():
        value[addr], value[addr + 1] = v >> 8, v & 0xFF

    for mode, old_frame_length, old_rate in ((5, 1407, 60.0), (4, 2815, 30.0)):
        config, setting = modes[mode]
        regs = pp_regs(data, desc, setting)
        assert set(regs) == set(value)
        for addr, offset in regs.items():
            struct.pack_into('<I', data, offset, value[addr])
        _, off, _ = desc[config]
        assert struct.unpack_from('<2I', data, off + 16) == (1936, 1090)
        struct.pack_into('<2I', data, off + 16, width, height)
        rec = pp_resolution(data, 5920, old_frame_length, 259200000, old_rate)
        # One stream (no PD), lineLengthPixelClock, frameLengthLines, min V blanking,
        # outputPixelClock, no binning, frameRate
        struct.pack_into('<I', data, rec + 4, 1)
        struct.pack_into('<2I', data, rec + 12, line_length, frame_length)
        struct.pack_into('<4I', data, rec + 24, frame_length - height - 10, 598400000, 1, 1)
        struct.pack_into('<d', data, rec + 40, 60.0)

    with open(file_path, 'wb') as f:
        f.write(data)


blob_fixups: blob_fixups_user_type = {
    'vendor/lib/hw/audio.primary.sdm845.so') : blob_fixup()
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
        # FindBestSensorMode: accept modes at least as fast as requested
        .sig_replace('30 EE 41 0A B0 EE C0 0A B4 EE C8 0A', '30 EE 41 0A B1 EE 40 0A B4 EE C8 0A')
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
