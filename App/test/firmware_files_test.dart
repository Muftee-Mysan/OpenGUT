import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:opengut_app/files_tab.dart';
import 'package:opengut_app/firmware.dart';
import 'package:opengut_app/opengut_ble.dart';
import 'package:opengut_app/smp.dart';

void main() {
  group('CBOR', () {
    test('decodes the board\'s indefinite-length reply (bf 62 72 63 08 ff = {rc: 8})', () {
      final body = Cbor.decode(Uint8List.fromList([0xbf, 0x62, 0x72, 0x63, 0x08, 0xff]));
      expect(body, {'rc': 8});
    });

    test('round-trips an upload request', () {
      final data = Uint8List.fromList(List.generate(300, (i) => i & 0xff));
      final encoded = Cbor.encode({'image': 0, 'len': 319772, 'off': 0, 'data': data, 'ok': true});
      final decoded = Cbor.decode(encoded) as Map;
      expect(decoded['len'], 319772);
      expect(decoded['ok'], isTrue);
      expect(decoded['data'], data);
    });

    test('a 2 KB packet: data room matches the encoded size', () {
      // As in SmpClient.uploadImage: room = packet - header - empty body - 2.
      const maxPacket = 2048;
      final body = <String, Object>{'off': 123456, 'data': Uint8List(0)};
      final room = maxPacket - 8 - Cbor.encode(body).length - 2;
      body['data'] = Uint8List(room);
      expect(8 + Cbor.encode(body).length, maxPacket);
    });
  });

  group('firmware versions', () {
    test('parses the formats the board and GitHub use', () {
      expect(FwVersion.tryParse('1.2.0+8'), const FwVersion(1, 2, 0, 8)); // Device Information
      expect(FwVersion.tryParse('1.2.0.8'), const FwVersion(1, 2, 0, 8)); // mcumgr image list
      expect(FwVersion.tryParse('v2.0.0'), const FwVersion(2, 0, 0)); // release tag
      expect(FwVersion.tryParse('unknown'), isNull);
      expect(const FwVersion(2, 0, 0) > const FwVersion(1, 2, 0, 8), isTrue);
      expect(const FwVersion(1, 2, 0, 8).toString(), '1.2.0+8');
    });

    test('reads the version from an MCUboot header', () {
      final image = McubootImage.parse(fakeImageHeader(const FwVersion(2, 0, 0, 3), imageSize: 100));
      expect(image.version, const FwVersion(2, 0, 0, 3));
    });

    test('refuses a .hex or a truncated image', () {
      expect(() => McubootImage.parse(Uint8List.fromList(List.filled(8, ':10000000'.codeUnits).expand((e) => e).toList())),
          throwsFormatException);
      final cut = fakeImageHeader(const FwVersion(2, 0, 0), imageSize: 100).sublist(0, 80);
      expect(() => McubootImage.parse(cut), throwsFormatException);
    });

    test('finds the update file in a release', () {
      final m = FirmwareRelease.assetPattern.firstMatch('OpenGUT-Firmware-v2.0.0-board-v3-update.bin');
      expect(m?.group(1), 'v3');
      expect(FirmwareRelease.assetPattern.hasMatch('OpenGUT-Firmware-v2.0.0-board-v3.hex'), isFalse);
    });
  });

  test('status bit 7 is "firmware update running"', () {
    final bytes = [3, 0x80, 0, 2, 0xA0, 0x0F, 0x80, 0x3E, 0, 0, 0, 0, 0, 0, 0, 0];
    expect(OpenGutStatus.parse(bytes)!.updating, isTrue);
    bytes[1] = 0x6a;
    expect(OpenGutStatus.parse(bytes)!.updating, isFalse);
  });

  test('IMU file name follows the firmware (imu_log.c)', () {
    expect(FilesTab.imuFileFor('REC/rec0001_2026-12-14_20-10-38.wav'),
        'REC/rec0001_2026-12-14_20-10-38_imu.csv');
    expect(FilesTab.imuFileFor('REC/20261214_162302.WAV'), 'REC/20261214_162302_imu.csv');
  });
}
