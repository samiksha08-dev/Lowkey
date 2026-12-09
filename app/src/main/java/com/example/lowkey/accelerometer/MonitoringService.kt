package com.example.lowkey.accelerometer

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.provider.Settings
import android.util.Log
import androidx.core.content.ContextCompat
import com.example.lowkey.ml.BehaviourWindowProcessor
import com.example.lowkey.security.OwnerAuthManager
import com.example.lowkey.security.ProtectionOverlayService
import com.example.lowkey.security.SecurityManager

class MonitoringService : Service() {

    private lateinit var accelerometerCollector: AccelerometerCollector
    private lateinit var behaviourWindowProcessor: BehaviourWindowProcessor

    // One SecurityManager for the whole service, maintaining sticky protection state.
    private val securityManager = SecurityManager()

    // True while the protection overlay is active on screen; cleared only upon owner verification.
    @Volatile
    private var overlayShown = false

    private val ownerVerifiedReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            if (intent?.action == ProtectionOverlayService.ACTION_OWNER_VERIFIED) {
                securityManager.reset()
                overlayShown = false
                Log.i(
                    "LOWKEY_PROTECTION",
                    "Verification successful: trust meter reset, overlay removed (overlayState=INACTIVE)"
                )
            }
        }
    }

    override fun onCreate() {
        super.onCreate()

        createNotificationChannel()

        ContextCompat.registerReceiver(
            this,
            ownerVerifiedReceiver,
            IntentFilter(ProtectionOverlayService.ACTION_OWNER_VERIFIED),
            ContextCompat.RECEIVER_NOT_EXPORTED
        )

        behaviourWindowProcessor =
            BehaviourWindowProcessor(applicationContext) {
                windowStart,
                windowEnd,
                features,
                result ->

                val predictionLabel = if (result.isSuspicious) "SUSPICIOUS" else "GENUINE"

                Log.i(
                    "LOWKEY_SECURITY",
                    "Window [$windowStart, $windowEnd) completed: " +
                        "taps=${features.tapCount.toInt()}, scrolls=${features.scrollCount.toInt()}, " +
                        "accSamples=${features.accelerometerSampleCount}, " +
                        "rfProbability=${"%.6f".format(result.impostorProbability)}, " +
                        "threshold=${result.threshold}, prediction=$predictionLabel, " +
                        "overlayActive=$overlayShown"
                )

                val state = securityManager.evaluateImpostorProbability(
                    impostorProbability = result.impostorProbability,
                    threshold = result.threshold
                )

                handleSecurityState(
                    state = state,
                    impostorProbability = result.impostorProbability,
                    threshold = result.threshold
                )
            }

        accelerometerCollector = AccelerometerCollector(this) { record ->
            saveRecord(record)
            behaviourWindowProcessor.onAccelerometerRecord(record)
        }
    }

    override fun onStartCommand(
        intent: Intent?,
        flags: Int,
        startId: Int
    ): Int {
        startMonitoringService()

        if (!OwnerAuthManager.hasSecureMonitoringCredential(this)) {
            Log.w(
                "LOWKEY_SERVICE",
                "Monitoring start blocked: no owner PIN configured"
            )
            getSharedPreferences(OwnerAuthManager.PREFS_NAME, MODE_PRIVATE)
                .edit()
                .putBoolean("isMonitoring", false)
                .commit()
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return START_NOT_STICKY
        }

        if (intent?.action == ACTION_TEST_METER) {
            Log.i("LOWKEY_SECURITY", "Debug: forcing suspicious windows")
            handleSecurityState(
                state = securityManager.debugForceSuspicious(),
                impostorProbability = 1.0,
                threshold = SecurityManager.FROZEN_RF_THRESHOLD
            )
            return START_STICKY
        }

        if (intent?.action == "TEST_PROTECTION") {
            if (startProtectionOverlay()) {
                overlayShown = true
            }
            return START_NOT_STICKY
        }

        val preferences = getSharedPreferences(OwnerAuthManager.PREFS_NAME, MODE_PRIVATE)
        preferences.edit()
            .putBoolean("isMonitoring", true)
            .commit()

        if (!ProtectionOverlayService.isShowing) {
            overlayShown = false
            securityManager.reset()
        }

        accelerometerCollector.start()
        Log.i(
            "LOWKEY_SERVICE",
            "Monitoring started (overlayState=${if (ProtectionOverlayService.isShowing) "ACTIVE" else "INACTIVE"})"
        )

        return START_STICKY
    }

    private fun startMonitoringService() {
        val notification = createNotification()

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(
                NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
            )
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
    }

    override fun onDestroy() {
        try {
            unregisterReceiver(ownerVerifiedReceiver)
        } catch (_: IllegalArgumentException) {
            // Receiver was not registered.
        }

        if (::accelerometerCollector.isInitialized) {
            accelerometerCollector.stop()
        }

        if (::behaviourWindowProcessor.isInitialized) {
            behaviourWindowProcessor.close()
        }

        securityManager.reset()
        overlayShown = false
        if (ProtectionOverlayService.isShowing) {
            stopService(Intent(this, ProtectionOverlayService::class.java))
        }

        val preferences = getSharedPreferences(OwnerAuthManager.PREFS_NAME, MODE_PRIVATE)
        preferences.edit()
            .putBoolean("isMonitoring", false)
            .commit()

        Log.i("LOWKEY_SERVICE", "Monitoring service destroyed and cleaned up")

        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? {
        return null
    }

    /** Starts the protection overlay. Returns true if it was started. */
    private fun startProtectionOverlay(): Boolean {
        if (!Settings.canDrawOverlays(this)) {
            Log.e(
                "LOWKEY_PROTECTION",
                "Cannot activate protection overlay: SYSTEM_ALERT_WINDOW permission missing"
            )
            return false
        }

        if (ProtectionOverlayService.isShowing) {
            Log.i("LOWKEY_PROTECTION", "Overlay already active; duplicate activation prevented")
            return true
        }

        return try {
            startService(Intent(this, ProtectionOverlayService::class.java))
            Log.i("LOWKEY_PROTECTION", "Overlay activated (overlayState=ACTIVE)")
            true
        } catch (e: Exception) {
            Log.e("LOWKEY_PROTECTION", "Failed to start ProtectionOverlayService", e)
            false
        }
    }

    private fun handleSecurityState(
        state: SecurityManager.SecurityState,
        impostorProbability: Double,
        threshold: Double
    ) {
        when (state) {
            SecurityManager.SecurityState.SUSPICIOUS -> {
                if (!overlayShown || !ProtectionOverlayService.isShowing) {
                    val started = startProtectionOverlay()
                    if (started) {
                        overlayShown = true
                    }
                    Log.w(
                        "LOWKEY_PROTECTION",
                        "SUSPICIOUS window (p=${"%.6f".format(impostorProbability)} >= $threshold): " +
                            "overlayActivated=$started"
                    )
                } else {
                    Log.i(
                        "LOWKEY_PROTECTION",
                        "Overlay remains ACTIVE awaiting owner verification"
                    )
                }
            }

            SecurityManager.SecurityState.NEEDS_VERIFICATION -> {
                if (!overlayShown || !ProtectionOverlayService.isShowing) {
                    val started = startProtectionOverlay()
                    if (started) {
                        overlayShown = true
                    }
                    Log.w(
                        "LOWKEY_PROTECTION",
                        "NEEDS_VERIFICATION: verification prompt activated=$started"
                    )
                }
            }

            SecurityManager.SecurityState.GENUINE -> {
                if (overlayShown && ProtectionOverlayService.isShowing) {
                    Log.i(
                        "LOWKEY_PROTECTION",
                        "Genuine window observed, but overlay remains ACTIVE until owner verifies"
                    )
                } else {
                    Log.i(
                        "LOWKEY_SECURITY",
                        "GENUINE window (p=${"%.6f".format(impostorProbability)} < $threshold): overlayState=INACTIVE"
                    )
                }
            }
        }
    }

    private var savedRecordCount = 0

    private fun saveRecord(record: BehaviourRecord) {
        val fileName = "accelerometer_data.csv"

        try {
            val fileExists = fileList().contains(fileName)

            openFileOutput(fileName, MODE_APPEND).use { outputStream ->
                if (!fileExists) {
                    outputStream.write("timestamp,x,y,z,accuracy\n".toByteArray())
                }
                val data =
                    "${record.timestamp},${record.x},${record.y}," +
                        "${record.z},${record.accuracy}\n"
                outputStream.write(data.toByteArray())
            }

            savedRecordCount++
            if (savedRecordCount == 1 || savedRecordCount % 100 == 0) {
                Log.d(
                    "LOWKEY_ACCEL",
                    "Records saved=$savedRecordCount, latest=${record.timestamp}"
                )
            }
        } catch (e: Exception) {
            Log.e("LOWKEY_ACCEL", "Failed to save accelerometer record", e)
        }
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                "LOWKEY Monitoring",
                NotificationManager.IMPORTANCE_LOW
            )
            val notificationManager =
                getSystemService(NotificationManager::class.java)
            notificationManager.createNotificationChannel(channel)
        }
    }

    private fun createNotification(): Notification {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(this, CHANNEL_ID)
                .setContentTitle("LOWKEY Monitoring")
                .setContentText("Behavioural monitoring is active")
                .setSmallIcon(android.R.drawable.ic_menu_compass)
                .build()
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(this)
                .setContentTitle("LOWKEY Monitoring")
                .setContentText("Behavioural monitoring is active")
                .setSmallIcon(android.R.drawable.ic_menu_compass)
                .build()
        }
    }

    companion object {
        const val ACTION_TEST_METER = "TEST_METER"
        private const val CHANNEL_ID = "LOWKEY_MONITORING"
        private const val NOTIFICATION_ID = 1001
    }
}
