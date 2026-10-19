import 'dart:typed_data';

/// IMA ADPCM, matching the decoder in Firmware/src/phone_stream.c.
class ImaAdpcm {
  static const stepTable = <int>[
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66, 73,
    80, 88, 97, 107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494,
    544, 598, 658, 724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272, 2499,
    2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442,
    11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
  ];
  static const indexTable = <int>[-1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8];

  int predictor = 0;
  int index = 0;

  /// Encodes one sample to a 4-bit code, updating the state exactly as the decoder will.
  int encode(int sample) {
    final step = stepTable[index];
    var diff = sample - predictor;
    var code = 0;
    if (diff < 0) {
      code = 8;
      diff = -diff;
    }
    if (diff >= step) {
      code |= 4;
      diff -= step;
    }
    if (diff >= step >> 1) {
      code |= 2;
      diff -= step >> 1;
    }
    if (diff >= step >> 2) {
      code |= 1;
    }

    _apply(code);
    return code;
  }

  /// The decoder's reconstruction step (also used by [encode] to stay in sync).
  int decode(int code) {
    _apply(code);
    return predictor;
  }

  void _apply(int code) {
    final step = stepTable[index];
    var diff = step >> 3;
    if (code & 4 != 0) diff += step;
    if (code & 2 != 0) diff += step >> 1;
    if (code & 1 != 0) diff += step >> 2;
    predictor += (code & 8 != 0) ? -diff : diff;
    predictor = predictor.clamp(-32768, 32767);
    index = (index + indexTable[code & 0x0F]).clamp(0, 88);
  }
}

/// Builds phone-stream packets:
/// [u16 seq][i16 predictor L][u8 index L][i16 predictor R][u8 index R] + one byte per frame
/// (left code in the low nibble, right in the high nibble).
class PhoneStreamEncoder {
  static const headerSize = 8;

  final _left = ImaAdpcm();
  final _right = ImaAdpcm();
  int _sequence = 0;

  Uint8List packet(Int16List stereo, int firstFrame, int frames) {
    final out = Uint8List(headerSize + frames);
    final header = ByteData.sublistView(out);
    header.setUint16(0, _sequence, Endian.little);
    header.setInt16(2, _left.predictor, Endian.little);
    header.setUint8(4, _left.index);
    header.setInt16(5, _right.predictor, Endian.little);
    header.setUint8(7, _right.index);
    _sequence = (_sequence + 1) & 0xFFFF;

    for (var i = 0; i < frames; i++) {
      final f = firstFrame + i;
      final l = _left.encode(stereo[2 * f]);
      final r = _right.encode(stereo[2 * f + 1]);
      out[headerSize + i] = l | (r << 4);
    }
    return out;
  }
}
