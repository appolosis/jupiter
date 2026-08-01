package dev.jupiter.sender

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.util.DisplayMetrics
import android.view.Display
import android.view.WindowManager
import androidx.core.app.NotificationCompat

/**
 * Foreground service owning the whole capture pipeline for one cast
 * session: MediaProjection -> VirtualDisplay -> H264Encoder -> CastClient.
 *
 * Must call startForeground() immediately in onStartCommand (before doing
 * anything else) -- MediaProjection can only be acquired from a process
 * that is already in the foreground, per Android 10+ restrictions.
 */
class CastService : Service() {

    companion object {
        const val ACTION_START = "dev.jupiter.sender.action.START"
        const val ACTION_STOP = "dev.jupiter.sender.action.STOP"
        const val EXTRA_RESULT_CODE = "resultCode"
        const val EXTRA_RESULT_DATA = "resultData"
        const val EXTRA_HOST = "host"
        const val EXTRA_PORT = "port"
        private const val NOTIFICATION_CHANNEL_ID = "jupiter_service"
        private const val NOTIFICATION_ID = 1
    }

    private var mediaProjection: MediaProjection? = null
    private var virtualDisplay: VirtualDisplay? = null
    private var encoder: H264Encoder? = null
    private var client: CastClient? = null
    private val mainHandler = Handler(Looper.getMainLooper())

    private var currentWidth = 0
    private var currentHeight = 0
    private var displayManager: DisplayManager? = null

    private val projectionCallback = object : MediaProjection.Callback() {
        override fun onStop() {
            stopCasting()
            stopSelf()
        }
    }

    // The VirtualDisplay/encoder are sized once at creation and don't
    // follow device rotation on their own -- without this, rotating the
    // phone to landscape keeps streaming portrait-shaped frames forever.
    // We watch the *real* display (not the virtual one we created) and
    // re-create the capture pipeline whenever its pixel dimensions swap,
    // reusing the same MediaProjection/CastClient so the socket stays up.
    private val displayListener = object : DisplayManager.DisplayListener {
        override fun onDisplayAdded(displayId: Int) {}
        override fun onDisplayRemoved(displayId: Int) {}
        override fun onDisplayChanged(displayId: Int) {
            if (displayId != Display.DEFAULT_DISPLAY) return
            val projection = mediaProjection ?: return
            val castClient = client ?: return
            val metrics = DisplayMetrics()
            @Suppress("DEPRECATION")
            val wm = getSystemService(WINDOW_SERVICE) as WindowManager
            @Suppress("DEPRECATION")
            wm.defaultDisplay.getRealMetrics(metrics)
            if (metrics.widthPixels == currentWidth && metrics.heightPixels == currentHeight) return
            mainHandler.post {
                virtualDisplay?.release()
                encoder?.stop()
                beginMirroring(projection, castClient)
            }
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                stopCasting()
                stopSelf()
                return START_NOT_STICKY
            }
            ACTION_START -> {
                startForeground(NOTIFICATION_ID, buildNotification())
                val resultCode = intent.getIntExtra(EXTRA_RESULT_CODE, 0)
                val resultData = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    intent.getParcelableExtra(EXTRA_RESULT_DATA, Intent::class.java)
                } else {
                    @Suppress("DEPRECATION")
                    intent.getParcelableExtra(EXTRA_RESULT_DATA)
                }
                val host = intent.getStringExtra(EXTRA_HOST)
                val port = intent.getIntExtra(EXTRA_PORT, 9099)
                if (resultData != null && host != null) {
                    startCasting(resultCode, resultData, host, port)
                } else {
                    stopSelf()
                }
            }
        }
        return START_NOT_STICKY
    }

    private fun startCasting(resultCode: Int, resultData: Intent, host: String, port: Int) {
        val projectionManager = getSystemService(MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        val projection = projectionManager.getMediaProjection(resultCode, resultData) ?: return
        mediaProjection = projection
        projection.registerCallback(projectionCallback, null)

        val dm = getSystemService(DisplayManager::class.java)
        displayManager = dm
        dm.registerDisplayListener(displayListener, mainHandler)

        // The socket connect is blocking, so it happens off the main thread;
        // everything else (MediaCodec, VirtualDisplay) is set up back on the
        // main thread once we know the connection actually succeeded.
        Thread {
            val castClient = CastClient(host, port)
            val connected = castClient.connect()
            mainHandler.post {
                if (!connected) {
                    stopSelf()
                    return@post
                }
                client = castClient
                beginMirroring(projection, castClient)
            }
        }.start()
    }

    private fun beginMirroring(projection: MediaProjection, castClient: CastClient) {
        val metrics = DisplayMetrics()
        val wm = getSystemService(WINDOW_SERVICE) as WindowManager
        @Suppress("DEPRECATION")
        wm.defaultDisplay.getRealMetrics(metrics)
        val width = metrics.widthPixels
        val height = metrics.heightPixels
        val density = metrics.densityDpi
        currentWidth = width
        currentHeight = height

        val videoEncoder = H264Encoder(width, height) { data, offset, length ->
            castClient.sendFrame(data, offset, length)
        }
        encoder = videoEncoder
        videoEncoder.start()

        virtualDisplay = projection.createVirtualDisplay(
            "Jupiter",
            width, height, density,
            DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
            videoEncoder.inputSurface, null, null,
        )
    }

    private fun stopCasting() {
        displayManager?.unregisterDisplayListener(displayListener)
        displayManager = null
        virtualDisplay?.release(); virtualDisplay = null
        encoder?.stop(); encoder = null
        client?.disconnect(); client = null
        mediaProjection?.unregisterCallback(projectionCallback)
        mediaProjection?.stop(); mediaProjection = null
    }

    override fun onDestroy() {
        stopCasting()
        super.onDestroy()
    }

    private fun buildNotification(): Notification {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                NOTIFICATION_CHANNEL_ID, "Jupiter", NotificationManager.IMPORTANCE_LOW,
            )
            val nm = getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(channel)
        }

        val stopIntent = Intent(this, CastService::class.java).setAction(ACTION_STOP)
        val stopPendingIntent = PendingIntent.getService(
            this, 0, stopIntent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )

        return NotificationCompat.Builder(this, NOTIFICATION_CHANNEL_ID)
            .setContentTitle(getString(R.string.app_name))
            .setContentText(getString(R.string.status_casting))
            .setSmallIcon(android.R.drawable.ic_menu_camera)
            .addAction(0, getString(R.string.stop), stopPendingIntent)
            .setOngoing(true)
            .build()
    }
}
