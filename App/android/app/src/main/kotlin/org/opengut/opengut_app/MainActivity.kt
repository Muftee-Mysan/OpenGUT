package org.opengut.opengut_app

import android.os.Handler
import android.os.Looper
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import java.util.concurrent.Executors

class MainActivity : FlutterActivity() {
    private val decoderThread = Executors.newSingleThreadExecutor()
    private val mainHandler = Handler(Looper.getMainLooper())

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)

        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "org.opengut/audio_decoder")
            .setMethodCallHandler { call, result ->
                if (call.method != "decode") {
                    result.notImplemented()
                    return@setMethodCallHandler
                }

                val path = call.argument<String>("path")
                val rate = call.argument<Int>("sampleRate") ?: 8000
                if (path == null) {
                    result.error("ARGS", "Missing file path", null)
                    return@setMethodCallHandler
                }

                // Decoding a long MP3 takes a moment: keep it off the UI thread.
                decoderThread.execute {
                    try {
                        val decoded = AudioDecoder.decode(applicationContext, path, rate)
                        mainHandler.post {
                            result.success(
                                mapOf(
                                    "pcm" to decoded.pcm,
                                    "frames" to decoded.frames,
                                    "sourceRate" to decoded.sourceRate,
                                    "sourceChannels" to decoded.sourceChannels,
                                )
                            )
                        }
                    } catch (e: Exception) {
                        mainHandler.post { result.error("DECODE", e.message ?: e.toString(), null) }
                    }
                }
            }
    }
}
