package dev.jupiter.sender

import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaCodecList
import android.media.MediaFormat
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.util.Log
import android.view.Surface

private const val TAG = "Jupiter/Encoder"

/**
 * MediaCodec H.264 encoder tuned for low latency, driven by a Surface
 * input (fed directly by the VirtualDisplay -- no extra copy through
 * app memory). Output buffers are already Annex-B (start-code prefixed)
 * NAL units including inline SPS/PPS, which is exactly the wire format
 * CastServer streams out byte-for-byte.
 */
class H264Encoder(
    width: Int,
    height: Int,
    bitRate: Int = 8_000_000,
    frameRate: Int = 60,
    private val onEncodedFrame: (data: ByteArray, offset: Int, length: Int) -> Unit,
) {
    private val codec: MediaCodec
    val inputSurface: Surface

    // MediaCodec.setCallback(callback) with no explicit Handler runs the
    // callback on whichever thread called setCallback() -- which is the
    // main thread here, since H264Encoder is constructed from a
    // mainHandler.post{} in CastService. onOutputBufferAvailable() below
    // does a blocking socket write via onEncodedFrame(), which crashes
    // with NetworkOnMainThreadException if it ends up on the main thread.
    // Giving MediaCodec its own HandlerThread keeps all of that off the UI thread.
    private val callbackThread = HandlerThread("H264Encoder-callback").apply { start() }
    private val callbackHandler = Handler(callbackThread.looper)
    private var loggedFirstFrame = false

    init {
        val format = MediaFormat.createVideoFormat("video/avc", width, height).apply {
            setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface)
            setInteger(MediaFormat.KEY_BIT_RATE, bitRate)
            setInteger(MediaFormat.KEY_FRAME_RATE, frameRate)
            setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 2)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                setInteger(MediaFormat.KEY_BITRATE_MODE, MediaCodecInfo.EncoderCapabilities.BITRATE_MODE_CBR)
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                // 0 = encoder should hold as few frames as possible before emitting output.
                setInteger(MediaFormat.KEY_LATENCY, 0)
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                setInteger(MediaFormat.KEY_PRIORITY, 0) // realtime
            }
        }

        // createEncoderByType() just grabs *some* H.264 encoder -- on
        // multi-codec devices that isn't guaranteed to be one that actually
        // supports Surface input with this exact format. Qualcomm's Venus/
        // IRIS4 video hardware on this device silently accepted a codec
        // that then rejected every frame at the driver level ("Unsupported
        // colorformat"). Explicitly resolving a codec name via
        // findEncoderForFormat() is the robust way to guarantee the chosen
        // encoder actually supports what we're about to configure.
        val codecName = MediaCodecList(MediaCodecList.REGULAR_CODECS).findEncoderForFormat(format)
            ?: throw IllegalStateException("No encoder found for video/avc with this format")
        Log.i(TAG, "Using encoder: $codecName for ${width}x$height")
        codec = MediaCodec.createByCodecName(codecName)

        // setCallback() must be called before configure() -- that's what puts
        // the codec into asynchronous (callback-driven) mode in the first place.
        codec.setCallback(object : MediaCodec.Callback() {
            override fun onInputBufferAvailable(codec: MediaCodec, index: Int) {
                // Unused: input arrives via inputSurface, not queued buffers.
            }

            override fun onOutputBufferAvailable(codec: MediaCodec, index: Int, info: MediaCodec.BufferInfo) {
                if (info.size > 0) {
                    val buffer = codec.getOutputBuffer(index)
                    if (buffer != null) {
                        val data = ByteArray(info.size)
                        buffer.position(info.offset)
                        buffer.limit(info.offset + info.size)
                        buffer.get(data)
                        if (!loggedFirstFrame) {
                            loggedFirstFrame = true
                            Log.i(TAG, "First encoded frame: ${data.size} bytes")
                        }
                        onEncodedFrame(data, 0, data.size)
                    }
                }
                codec.releaseOutputBuffer(index, false)
            }

            override fun onError(codec: MediaCodec, e: MediaCodec.CodecException) {
                Log.e(TAG, "MediaCodec error: ${e.diagnosticInfo}", e)
            }

            override fun onOutputFormatChanged(codec: MediaCodec, format: MediaFormat) {
                // No action needed: SPS/PPS are already inlined in the
                // Annex-B output buffers by the time onOutputBufferAvailable fires.
            }
        }, callbackHandler)
        codec.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
        inputSurface = codec.createInputSurface()
    }

    fun start() = codec.start()

    fun stop() {
        try { codec.stop() } catch (_: IllegalStateException) {}
        codec.release()
        inputSurface.release()
        callbackThread.quitSafely()
    }
}
