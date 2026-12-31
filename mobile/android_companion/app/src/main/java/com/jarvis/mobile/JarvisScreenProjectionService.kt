package com.jarvis.mobile

import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.util.Base64
import androidx.core.app.NotificationCompat
import java.io.ByteArrayOutputStream

/**
 * Real Android MediaProjection live screen-share service (works on Android 8..15 over CapCut,
 * WhatsApp, Instagram & every app) storing fresh JPEG frames for Vision AI + PC Web Mirror.
 */
class JarvisScreenProjectionService : Service() {

    companion object {
        const val CHANNEL_ID = "jarvis_screen_share_channel"
        const val NOTIF_ID = 4043
        const val EXTRA_RESULT_CODE = "result_code"
        const val EXTRA_DATA_INTENT = "data_intent"
        const val ACTION_STOP = "com.jarvis.mobile.SCREEN_SHARE_STOP"

        @Volatile
        var isActive: Boolean = false
            private set

        @Volatile
        var latestFrameB64: String? = null
            private set

        @Volatile
        var onFrameCaptured: ((String) -> Unit)? = null

        @Volatile
        private var cachedResultCode: Int = Activity.RESULT_CANCELED

        @Volatile
        private var cachedDataIntent: Intent? = null

        fun hasCachedPermission(): Boolean =
            cachedResultCode == Activity.RESULT_OK && cachedDataIntent != null

        fun startWithGrant(context: Context, resultCode: Int, data: Intent): Boolean {
            if (resultCode != Activity.RESULT_OK) return false
            cachedResultCode = resultCode
            cachedDataIntent = Intent(data)
            return startFromCache(context)
        }

        fun startFromCache(context: Context): Boolean {
            val data = cachedDataIntent ?: return false
            if (cachedResultCode != Activity.RESULT_OK) return false
            val intent = Intent(context.applicationContext, JarvisScreenProjectionService::class.java).apply {
                putExtra(EXTRA_RESULT_CODE, cachedResultCode)
                putExtra(EXTRA_DATA_INTENT, data)
            }
            runCatching {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    context.applicationContext.startForegroundService(intent)
                } else {
                    context.applicationContext.startService(intent)
                }
            }
            return true
        }

        fun stop(context: Context) {
            context.applicationContext.stopService(Intent(context.applicationContext, JarvisScreenProjectionService::class.java))
        }
    }

    private var projection: MediaProjection? = null
    private var virtualDisplay: VirtualDisplay? = null
    private var imageReader: ImageReader? = null
    private var captureThread: HandlerThread? = null
    private var captureHandler: Handler? = null
    private var lastFrameMs: Long = 0L

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        createChannel()
        val notif = buildNotification()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION)
        } else {
            startForeground(NOTIF_ID, notif)
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopSelf()
            return START_NOT_STICKY
        }
        val code = intent?.getIntExtra(EXTRA_RESULT_CODE, Activity.RESULT_CANCELED) ?: Activity.RESULT_CANCELED
        @Suppress("DEPRECATION")
        val data = intent?.getParcelableExtra<Intent>(EXTRA_DATA_INTENT)
        if (code != Activity.RESULT_OK || data == null) {
            stopSelf()
            return START_NOT_STICKY
        }
        startProjection(code, data)
        return START_STICKY
    }

    private fun startProjection(resultCode: Int, data: Intent) {
        stopProjection()
        val mgr = getSystemService(MEDIA_PROJECTION_SERVICE) as? MediaProjectionManager ?: return
        val proj = runCatching { mgr.getMediaProjection(resultCode, data) }.getOrNull() ?: return
        projection = proj

        val dm = resources.displayMetrics
        val maxW = 720
        val scale = minOf(1f, maxW.toFloat() / maxOf(dm.widthPixels, dm.heightPixels).toFloat())
        val capW = (dm.widthPixels * scale).toInt().coerceAtLeast(240)
        val capH = (dm.heightPixels * scale).toInt().coerceAtLeast(240)
        val density = dm.densityDpi

        val ht = HandlerThread("JarvisScreenShare").apply { start() }
        captureThread = ht
        val handler = Handler(ht.looper)
        captureHandler = handler

        proj.registerCallback(object : MediaProjection.Callback() {
            override fun onStop() {
                stopSelf()
            }
        }, handler)

        val reader = ImageReader.newInstance(capW, capH, PixelFormat.RGBA_8888, 2)
        imageReader = reader
        reader.setOnImageAvailableListener({ r ->
            val now = System.currentTimeMillis()
            val img = runCatching { r.acquireLatestImage() }.getOrNull() ?: return@setOnImageAvailableListener
            try {
                if (now - lastFrameMs < 850L) return@setOnImageAvailableListener
                lastFrameMs = now
                val plane = img.planes[0]
                val rowStride = plane.rowStride
                val pixelStride = plane.pixelStride
                val rowPadding = rowStride - pixelStride * capW
                val bmpWidth = capW + rowPadding / pixelStride
                val rawBmp = Bitmap.createBitmap(bmpWidth, capH, Bitmap.Config.ARGB_8888)
                rawBmp.copyPixelsFromBuffer(plane.buffer)
                val cropped = Bitmap.createBitmap(rawBmp, 0, 0, capW, capH)
                if (rawBmp !== cropped) rawBmp.recycle()

                val baos = ByteArrayOutputStream()
                cropped.compress(Bitmap.CompressFormat.JPEG, 66, baos)
                cropped.recycle()
                val b64 = Base64.encodeToString(baos.toByteArray(), Base64.NO_WRAP)
                latestFrameB64 = b64
                onFrameCaptured?.invoke(b64)
            } catch (_: Exception) {
            } finally {
                runCatching { img.close() }
            }
        }, handler)

        virtualDisplay = proj.createVirtualDisplay(
            "JARVISLiveScreen",
            capW,
            capH,
            density,
            DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
            reader.surface,
            null,
            handler,
        )
        isActive = true
    }

    private fun stopProjection() {
        isActive = false
        runCatching { virtualDisplay?.release() }
        virtualDisplay = null
        runCatching { imageReader?.close() }
        imageReader = null
        runCatching { projection?.stop() }
        projection = null
        runCatching { captureThread?.quitSafely() }
        captureThread = null
        captureHandler = null
    }

    override fun onDestroy() {
        stopProjection()
        latestFrameB64 = null
        super.onDestroy()
    }

    private fun createChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val nm = getSystemService(NotificationManager::class.java) ?: return
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL_ID, "JARVIS Live Screen Share", NotificationManager.IMPORTANCE_LOW)
            )
        }
    }

    private fun buildNotification(): Notification {
        val openPi = PendingIntent.getActivity(
            this,
            51,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val stopPi = PendingIntent.getService(
            this,
            52,
            Intent(this, JarvisScreenProjectionService::class.java).apply { action = ACTION_STOP },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_menu_view)
            .setContentTitle("JARVIS Live Screen Share")
            .setContentText("Sharing screen securely with your JARVIS Co-Pilot")
            .setContentIntent(openPi)
            .addAction(android.R.drawable.ic_menu_close_clear_cancel, "Stop Share", stopPi)
            .setOngoing(true)
            .build()
    }
}
