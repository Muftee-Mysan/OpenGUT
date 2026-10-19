package org.opengut.opengut_app

import android.content.Context
import android.media.AudioFormat
import android.media.MediaCodec
import android.media.MediaExtractor
import android.media.MediaFormat
import android.net.Uri
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.PI
import kotlin.math.ceil
import kotlin.math.cos
import kotlin.math.floor
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.sin

/**
 * Decodes any audio file Android supports (MP3, AAC/M4A, WAV, FLAC, OGG...) with the
 * platform MediaCodec and resamples it to the board's phone-stream format:
 * 16-bit little-endian stereo at [outRate] Hz.
 */
object AudioDecoder {
    class Result(val pcm: ByteArray, val sourceRate: Int, val sourceChannels: Int, val frames: Int)

    private const val TIMEOUT_US = 10_000L

    /** [source] is a file path or a content:// URI from the system file picker. */
    fun decode(context: Context, source: String, outRate: Int): Result {
        val extractor = MediaExtractor()
        if (source.startsWith("content://")) {
            extractor.setDataSource(context, Uri.parse(source), null)
        } else {
            extractor.setDataSource(source)
        }

        val track = (0 until extractor.trackCount).firstOrNull {
            extractor.getTrackFormat(it).getString(MediaFormat.KEY_MIME)?.startsWith("audio/") == true
        } ?: throw IllegalArgumentException("No audio track in this file")
        extractor.selectTrack(track)

        val format = extractor.getTrackFormat(track)
        val codec = MediaCodec.createDecoderByType(format.getString(MediaFormat.KEY_MIME)!!)
        codec.configure(format, null, null, 0)
        codec.start()

        var rate = format.getInteger(MediaFormat.KEY_SAMPLE_RATE)
        var channels = format.getInteger(MediaFormat.KEY_CHANNEL_COUNT)
        var floatPcm = false
        val left = ShortList()
        val right = ShortList()
        val info = MediaCodec.BufferInfo()
        var inputDone = false
        var outputDone = false

        try {
            while (!outputDone) {
                if (!inputDone) {
                    val inIndex = codec.dequeueInputBuffer(TIMEOUT_US)
                    if (inIndex >= 0) {
                        val buffer = codec.getInputBuffer(inIndex)!!
                        val size = extractor.readSampleData(buffer, 0)
                        if (size < 0) {
                            codec.queueInputBuffer(inIndex, 0, 0, 0, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                            inputDone = true
                        } else {
                            codec.queueInputBuffer(inIndex, 0, size, extractor.sampleTime, 0)
                            extractor.advance()
                        }
                    }
                }

                when (val outIndex = codec.dequeueOutputBuffer(info, TIMEOUT_US)) {
                    MediaCodec.INFO_OUTPUT_FORMAT_CHANGED -> {
                        val out = codec.outputFormat
                        rate = out.getInteger(MediaFormat.KEY_SAMPLE_RATE)
                        channels = out.getInteger(MediaFormat.KEY_CHANNEL_COUNT)
                        floatPcm = out.containsKey(MediaFormat.KEY_PCM_ENCODING) &&
                            out.getInteger(MediaFormat.KEY_PCM_ENCODING) == AudioFormat.ENCODING_PCM_FLOAT
                    }
                    else -> if (outIndex >= 0) {
                        val buffer = codec.getOutputBuffer(outIndex)!!
                        buffer.position(info.offset)
                        buffer.limit(info.offset + info.size)
                        appendFrames(buffer.order(ByteOrder.LITTLE_ENDIAN), channels, floatPcm, left, right)
                        codec.releaseOutputBuffer(outIndex, false)
                        if (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) {
                            outputDone = true
                        }
                    }
                }
            }
        } finally {
            codec.stop()
            codec.release()
            extractor.release()
        }

        val outLeft = resample(left.toArray(), rate, outRate)
        val outRight = resample(right.toArray(), rate, outRate)
        val frames = min(outLeft.size, outRight.size)
        val pcm = ByteBuffer.allocate(frames * 4).order(ByteOrder.LITTLE_ENDIAN)
        for (i in 0 until frames) {
            pcm.putShort(outLeft[i])
            pcm.putShort(outRight[i])
        }
        return Result(pcm.array(), rate, channels, frames)
    }

    /** Mono is copied to both channels; more than two channels keeps the first two. */
    private fun appendFrames(buffer: ByteBuffer, channels: Int, floatPcm: Boolean, left: ShortList, right: ShortList) {
        val bytesPerSample = if (floatPcm) 4 else 2
        val frameBytes = bytesPerSample * channels
        while (buffer.remaining() >= frameBytes) {
            val l = readSample(buffer, floatPcm)
            val r = if (channels >= 2) readSample(buffer, floatPcm) else l
            repeat(channels - min(channels, 2)) { readSample(buffer, floatPcm) }
            left.add(l)
            right.add(r)
        }
    }

    private fun readSample(buffer: ByteBuffer, floatPcm: Boolean): Short =
        if (floatPcm) (buffer.float.coerceIn(-1f, 1f) * 32767f).roundToInt().toShort() else buffer.short

    /**
     * Windowed-sinc (Blackman) resampler. When downsampling, the cutoff sits at 95 %
     * of the output Nyquist so content above it cannot alias.
     */
    fun resample(input: ShortArray, inRate: Int, outRate: Int): ShortArray {
        if (inRate == outRate || input.isEmpty()) return input

        val ratio = outRate.toDouble() / inRate
        val cutoff = 0.95 * min(1.0, ratio)            // in cycles per input sample * 2
        val halfWidth = ceil(8.0 / cutoff).toInt()     // 8 zero crossings each side
        val outLength = floor(input.size * ratio).toInt()
        val output = ShortArray(outLength)

        for (n in 0 until outLength) {
            val t = n / ratio
            val centre = floor(t).toInt()
            var acc = 0.0
            for (k in centre - halfWidth + 1..centre + halfWidth) {
                if (k < 0 || k >= input.size) continue
                val x = t - k
                val window = 0.42 + 0.5 * cos(PI * x / halfWidth) + 0.08 * cos(2 * PI * x / halfWidth)
                val u = cutoff * x
                val sinc = if (u == 0.0) 1.0 else sin(PI * u) / (PI * u)
                acc += input[k] * cutoff * sinc * window
            }
            output[n] = acc.roundToInt().coerceIn(-32768, 32767).toShort()
        }
        return output
    }

    private class ShortList {
        private var data = ShortArray(1 shl 16)
        var size = 0
            private set

        fun add(value: Short) {
            if (size == data.size) data = data.copyOf(data.size * 2)
            data[size++] = value
        }

        fun toArray(): ShortArray = data.copyOf(size)
    }
}
