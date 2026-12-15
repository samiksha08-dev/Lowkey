
package com.example.lowkey.tap

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.AccessibilityServiceInfo
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.graphics.Bitmap
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.view.Display
import android.view.accessibility.AccessibilityEvent
import androidx.annotation.RequiresApi
import androidx.core.content.ContextCompat

class TapMonitoringService : AccessibilityService() {

    companion object {
        private const val TAG = "LowkeyTap"

        const val ACTION_DISABLE_ACCESSIBILITY =
            "com.example.lowkey.action.DISABLE_TAP_ACCESSIBILITY"

        @Volatile
        private var activeInstance: TapMonitoringService? = null

        fun isScreenshotCaptureAvailable(): Boolean {
            return Build.VERSION.SDK_INT >= Build.VERSION_CODES.R && activeInstance != null
        }

        /**
         * Captures a single screenshot in memory for the protection overlay blur fallback.
         * Respects Android FLAG_SECURE restrictions and never logs or persists screen content.
         */
        fun captureSingleScreenshot(onComplete: (Bitmap?) -> Unit) {
            val mainHandler = Handler(Looper.getMainLooper())
            val service = activeInstance
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R || service == null) {
                mainHandler.post { onComplete(null) }
                return
            }

            captureScreenshotApi30(service, mainHandler, onComplete)
        }

        @RequiresApi(Build.VERSION_CODES.R)
        private fun captureScreenshotApi30(
            service: TapMonitoringService,
            mainHandler: Handler,
            onComplete: (Bitmap?) -> Unit
        ) {
            try {
                service.takeScreenshot(
                    Display.DEFAULT_DISPLAY,
                    ContextCompat.getMainExecutor(service),
                    object : TakeScreenshotCallback {
                        override fun onSuccess(screenshot: ScreenshotResult) {
                            var softwareBitmap: Bitmap? = null
                            var hardwareBitmap: Bitmap? = null
                            val buffer = screenshot.hardwareBuffer
                            try {
                                hardwareBitmap = Bitmap.wrapHardwareBuffer(
                                    buffer,
                                    screenshot.colorSpace
                                )
                                if (hardwareBitmap != null) {
                                    softwareBitmap = hardwareBitmap.copy(
                                        Bitmap.Config.ARGB_8888,
                                        false
                                    )
                                }
                            } catch (e: Exception) {
                                Log.w(TAG, "Screenshot conversion failed: ${e.javaClass.simpleName}")
                                softwareBitmap = null
                            } finally {
                                hardwareBitmap?.recycle()
                                try {
                                    buffer.close()
                                } catch (_: Exception) {
                                }
                            }
                            onComplete(softwareBitmap)
                        }

                        override fun onFailure(errorCode: Int) {
                            Log.w(TAG, "Screenshot fallback unavailable (code=$errorCode)")
                            onComplete(null)
                        }
                    }
                )
            } catch (e: Exception) {
                Log.w(TAG, "Screenshot request rejected: ${e.javaClass.simpleName}")
                mainHandler.post { onComplete(null) }
            }
        }
    }

    private lateinit var tapRepository: TapRepository
    private var disableReceiverRegistered = false

    private val disableReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (intent.action == ACTION_DISABLE_ACCESSIBILITY) {
                Log.i(
                    TAG,
                    "Master Monitoring OFF received. Disabling Accessibility Service."
                )

                disableSelf()
            }
        }
    }

    override fun onServiceConnected() {
        super.onServiceConnected()
        activeInstance = this

        tapRepository = TapRepository(this)

        val info = serviceInfo ?: AccessibilityServiceInfo()

        info.eventTypes =
            AccessibilityEvent.TYPE_VIEW_CLICKED or
                    AccessibilityEvent.TYPE_VIEW_LONG_CLICKED or
                    AccessibilityEvent.TYPE_VIEW_SCROLLED

        info.feedbackType =
            AccessibilityServiceInfo.FEEDBACK_GENERIC

        // Include views marked not important for accessibility and secondary interactive windows
        // (such as dialogs and menus) so in-app taps are delivered without package filtering.
        info.flags =
            AccessibilityServiceInfo.DEFAULT or
                    AccessibilityServiceInfo.FLAG_INCLUDE_NOT_IMPORTANT_VIEWS or
                    AccessibilityServiceInfo.FLAG_RETRIEVE_INTERACTIVE_WINDOWS

        info.packageNames = null
        info.notificationTimeout = 0L

        setServiceInfo(info)

        registerDisableReceiver()

        Log.i(TAG, "Tap monitoring service connected")
    }

    private fun registerDisableReceiver() {
        if (disableReceiverRegistered) return

        val filter = IntentFilter(ACTION_DISABLE_ACCESSIBILITY)
        ContextCompat.registerReceiver(
            this,
            disableReceiver,
            filter,
            ContextCompat.RECEIVER_NOT_EXPORTED
        )

        disableReceiverRegistered = true

        Log.d(TAG, "Private disable receiver registered")
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        if (event == null || !::tapRepository.isInitialized) return

        val enabled = getSharedPreferences(
            "LowkeyUser",
            MODE_PRIVATE
        ).getBoolean("isMonitoring", false)

        // Never save events while master monitoring is OFF.
        if (!enabled) return

        val epochTimestamp = System.currentTimeMillis()

        when (event.eventType) {
            AccessibilityEvent.TYPE_VIEW_CLICKED -> handleTap(epochTimestamp)
            AccessibilityEvent.TYPE_VIEW_LONG_CLICKED -> handleLongPress(epochTimestamp)
            AccessibilityEvent.TYPE_VIEW_SCROLLED -> handleScroll(event, epochTimestamp)
            else -> Unit
        }
    }

    private fun handleTap(timestampMs: Long) {
        try {
            // Accessibility click events do not expose genuine raw touchscreen coordinates
            // or touch hold duration, and we must not inspect view text/node contents.
            val result = tapRepository.saveTap(
                TapEvent(
                    timestamp = timestampMs,
                    xPosition = null,
                    yPosition = null,
                    durationMs = null,
                    eventType = "TAP"
                )
            )

            Log.d(TAG, "Tap saved: rowId=$result")
        } catch (e: Exception) {
            Log.e(TAG, "Could not save tap event", e)
        }
    }

    private fun handleLongPress(timestampMs: Long) {
        try {
            val result = tapRepository.saveTap(
                TapEvent(
                    timestamp = timestampMs,
                    xPosition = null,
                    yPosition = null,
                    durationMs = null,
                    eventType = "LONG_PRESS"
                )
            )

            Log.d(TAG, "Long press saved: rowId=$result")
        } catch (e: Exception) {
            Log.e(TAG, "Could not save long press event", e)
        }
    }

    private fun handleScroll(event: AccessibilityEvent, timestampMs: Long) {
        try {
            val deltaX = if (
                Build.VERSION.SDK_INT >= Build.VERSION_CODES.P
            ) event.scrollDeltaX else null

            val deltaY = if (
                Build.VERSION.SDK_INT >= Build.VERSION_CODES.P
            ) event.scrollDeltaY else null

            val result = tapRepository.saveTap(
                TapEvent(
                    timestamp = timestampMs,
                    xPosition = null,
                    yPosition = null,
                    durationMs = null,
                    eventType = "SCROLL",
                    scrollX = event.scrollX,
                    scrollY = event.scrollY,
                    scrollDeltaX = deltaX,
                    scrollDeltaY = deltaY,
                    maxScrollX = event.maxScrollX,
                    maxScrollY = event.maxScrollY
                )
            )

            Log.d(
                TAG,
                "Scroll saved: x=${event.scrollX}, " +
                        "y=${event.scrollY}, " +
                        "deltaX=$deltaX, deltaY=$deltaY, rowId=$result"
            )
        } catch (e: Exception) {
            Log.e(TAG, "Could not save scroll event", e)
        }
    }

    override fun onInterrupt() {
        Log.d(TAG, "Monitoring interrupted")
    }

    override fun onUnbind(intent: Intent?): Boolean {
        if (activeInstance === this) {
            activeInstance = null
        }
        return super.onUnbind(intent)
    }

    override fun onDestroy() {
        if (activeInstance === this) {
            activeInstance = null
        }

        if (disableReceiverRegistered) {
            try {
                unregisterReceiver(disableReceiver)
            } catch (e: IllegalArgumentException) {
                Log.w(TAG, "Disable receiver was already unregistered")
            }

            disableReceiverRegistered = false
        }

        if (::tapRepository.isInitialized) {
            tapRepository.close()
        }

        Log.i(TAG, "Tap monitoring service destroyed")

        super.onDestroy()
    }
}
