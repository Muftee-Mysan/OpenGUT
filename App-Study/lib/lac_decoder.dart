import 'dart:typed_data';

/// Decoder for the firmware's LAC lossless audio packets.
///
/// Must match `audio_codec.h` / `audio_codec.c` in the firmware exactly.
/// Lossless: the samples that come out are bit-for-bit the samples the
/// firmware put in.
///
/// Payload layout (after the 2-byte frame index):
///   byte 0     : n = frames in this packet (1..255)
///   bitstream  : MSB first, one section per channel (L then R):
///                  order 2 bits  (0 = none, 1 = x[i-1], 2 = 2*x[i-1] - x[i-2])
///                  k     5 bits  (Rice parameter)
///                  `order` warm-up samples, 16 bits each
///                  n - order Rice-coded residuals
///   Rice code: u = zigzag(residual); q = u >> k;
///     q < 24 : q one-bits, a zero bit, then the k low bits of u
///     else   : 24 one-bits, then u in 20 bits (escape)
class LacDecoder {
  static const int maxFrames = 255;
  static const int maxOrder = 2;
  static const int maxK = 19;
  static const int escape = 24;
  static const int rawBits = 20;

  /// Decodes the payload that starts at [offset] in [data].
  /// Returns one [Int16List] per channel, or null if the payload is
  /// malformed (treat that packet as lost).
  static List<Int16List>? decode(Uint8List data, int offset, int channels) {
    final r = _BitReader(data, offset);

    final n = r.read(8);
    if (n <= 0) return null;

    final out = List<Int16List>.generate(channels, (_) => Int16List(n));

    for (int c = 0; c < channels; c++) {
      final order = r.read(2);
      final k = r.read(5);
      if (order < 0 || order > maxOrder || order > n || k < 0 || k > maxK) {
        return null;
      }

      final x = out[c];

      // Warm-up samples are stored raw (16-bit two's complement).
      for (int i = 0; i < order; i++) {
        final v = r.read(16);
        if (v < 0) return null;
        x[i] = v; // Int16List keeps the low 16 bits -> correct signed value
      }

      for (int i = order; i < n; i++) {
        // Unary part: count one-bits up to a zero or the escape length.
        int q = 0;
        while (true) {
          final bit = r.read(1);
          if (bit < 0) return null;
          if (bit == 0) break;
          q++;
          if (q == escape) break;
        }

        int u;
        if (q == escape) {
          u = r.read(rawBits);
          if (u < 0) return null;
        } else {
          final low = r.read(k);
          if (low < 0) return null;
          u = (q << k) | low;
        }

        final e = (u >> 1) ^ -(u & 1); // undo zigzag

        int pred = 0;
        if (order == 1) {
          pred = x[i - 1];
        } else if (order == 2) {
          pred = 2 * x[i - 1] - x[i - 2];
        }

        final s = pred + e;
        if (s < -32768 || s > 32767) return null;
        x[i] = s;
      }
    }

    return out;
  }
}

class _BitReader {
  final Uint8List _buf;
  final int _lenBits;
  int _pos;

  _BitReader(this._buf, int offsetBytes)
      : _lenBits = _buf.length * 8,
        _pos = offsetBytes * 8;

  /// Reads [nbits] (0..32) bits MSB first. Returns -1 past the end.
  int read(int nbits) {
    if (_pos + nbits > _lenBits) return -1;
    int v = 0;
    for (int i = 0; i < nbits; i++) {
      final bit = (_buf[_pos >> 3] >> (7 - (_pos & 7))) & 1;
      v = (v << 1) | bit;
      _pos++;
    }
    return v;
  }
}