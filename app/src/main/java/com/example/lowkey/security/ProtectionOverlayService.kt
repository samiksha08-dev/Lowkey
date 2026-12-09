package com.example.lowkey.security

import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.IBinder
import android.provider.Settings
import android.text.InputFilter
import android.text.InputType
import android.util.Log
import android.view.Gravity
import android.view.KeyEvent
import android.view.View
import android.view.WindowManager
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.content.ContextCompat

class ProtectionOverlayService : Service() {

    companion object {
        private const val TAG = "LOWKEY_PROTECTION"

        // Sent when the owner successfully verifies and dismisses the overlay.
        const val ACTION_OWNER_VERIFIED = "com.example.lowkey.OWNER_VERIFIED"

        @Volatile
        var isShowing: Boolean = false
            private set
    }

    private lateinit var windowManager: WindowManager
    private var protectionView: LinearLayout? = null
    private var biometricReceiverRegistered = false

    private val biometricCancelledReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            if (intent?.action == OwnerBiometricActivity.ACTION_BIOMETRIC_CANCELLED) {
                protectionView?.visibility = View.VISIBLE
                Log.i(TAG, "System verification cancelled; protection overlay restored")
            }
        }
    }

    override fun onCreate() {
        super.onCreate()
        windowManager = getSystemService(WINDOW_SERVICE) as WindowManager

        ContextCompat.registerReceiver(
            this,
            biometricCancelledReceiver,
            IntentFilter(OwnerBiometricActivity.ACTION_BIOMETRIC_CANCELLED),
            ContextCompat.RECEIVER_NOT_EXPORTED
        )
        biometricReceiverRegistered = true

        showProtectionOverlay()
    }

    override fun onStartCommand(
        intent: Intent?,
        flags: Int,
        startId: Int
    ): Int {
        if (protectionView == null) {
            showProtectionOverlay()
        } else {
            protectionView?.visibility = View.VISIBLE
        }
        return START_NOT_STICKY
    }

    private fun showProtectionOverlay() {
        if (protectionView != null) return

        if (!Settings.canDrawOverlays(this)) {
            Log.e(TAG, "Cannot show protection overlay: SYSTEM_ALERT_WINDOW permission missing")
            isShowing = false
            stopSelf()
            return
        }

        val hasOwnerPin = OwnerAuthManager.hasOwnerPin(this)
        val biometricReady = OwnerAuthManager.isFingerprintUnlockReady(this)
        val deviceCredentialReady = OwnerAuthManager.isDeviceCredentialAvailable(this)

        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding(56, 56, 56, 56)
            setBackgroundColor(Color.argb(228, 14, 19, 25))
            isFocusableInTouchMode = true
            requestFocus()
            setOnKeyListener { _, keyCode, _ ->
                keyCode == KeyEvent.KEYCODE_BACK || keyCode == KeyEvent.KEYCODE_ESCAPE
            }
        }

        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(48, 48, 48, 48)
            background = GradientDrawable().apply {
                setColor(Color.rgb(26, 34, 44))
                cornerRadius = 28f
                setStroke(2, Color.rgb(65, 90, 118))
            }
        }

        val title = TextView(this).apply {
            text = "Identity Verification Required"
            textSize = 21f
            setTextColor(Color.WHITE)
            gravity = Gravity.CENTER
        }

        val messageText = when {
            hasOwnerPin ->
                "Suspicious behaviour detected.\n" +
                    "Verify your 4-digit Owner PIN, fingerprint, or device lock to unlock."
            biometricReady || deviceCredentialReady ->
                "Suspicious behaviour detected.\n" +
                    "No Owner PIN is configured. Authenticate with your fingerprint or Android device lock to unlock."
            else ->
                "No Owner PIN or Android device lock is configured.\n" +
                    "Set up a device lock in Android Settings or configure an Owner PIN before using protection."
        }

        val message = TextView(this).apply {
            text = messageText
            textSize = 15f
            setTextColor(Color.rgb(205, 214, 224))
            gravity = Gravity.CENTER
            setPadding(8, 20, 8, 28)
        }

        val errorLabel = TextView(this).apply {
            text = ""
            textSize = 13f
            setTextColor(Color.rgb(255, 118, 117))
            gravity = Gravity.CENTER
            visibility = View.GONE
            setPadding(8, 0, 8, 16)
        }

        card.addView(title)
        card.addView(message)
        card.addView(errorLabel)

        if (hasOwnerPin) {
            val inputField = EditText(this).apply {
                hint = "Enter 4-digit Owner PIN"
                setHintTextColor(Color.rgb(140, 156, 173))
                setTextColor(Color.WHITE)
                textSize = 17f
                gravity = Gravity.CENTER
                setPadding(28, 24, 28, 24)
                background = GradientDrawable().apply {
                    setColor(Color.rgb(18, 24, 31))
                    cornerRadius = 16f
                    setStroke(2, Color.rgb(78, 102, 128))
                }
                inputType = InputType.TYPE_CLASS_NUMBER or
                    InputType.TYPE_NUMBER_VARIATION_PASSWORD
                filters = arrayOf(InputFilter.LengthFilter(4))
            }

            val inputLp = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply {
                bottomMargin = 24
            }
            card.addView(inputField, inputLp)

            val verifyButton = TextView(this).apply {
                text = "VERIFY PIN & UNLOCK"
                textSize = 15f
                setTextColor(Color.WHITE)
                gravity = Gravity.CENTER
                setPadding(36, 26, 36, 26)
                background = GradientDrawable().apply {
                    setColor(Color.rgb(37, 99, 235))
                    cornerRadius = 16f
                }
                setOnClickListener {
                    val entered = inputField.text.toString()
                    val matched = OwnerAuthManager.verifyOwnerPin(
                        this@ProtectionOverlayService,
                        entered
                    )
                    if (matched) {
                        Log.i(TAG, "Owner PIN verification succeeded")
                        inputField.setText("")
                        completeOwnerVerification()
                    } else {
                        Log.w(TAG, "Owner PIN verification failed")
                        inputField.setText("")
                        errorLabel.text = "Incorrect PIN. Screen remains protected."
                        errorLabel.visibility = View.VISIBLE
                    }
                }
            }
            val btnLp = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            )
            card.addView(verifyButton, btnLp)
        }

        if (biometricReady) {
            val bioButton = TextView(this).apply {
                text = "USE FINGERPRINT"
                textSize = 14f
                setTextColor(Color.rgb(191, 219, 254))
                gravity = Gravity.CENTER
                setPadding(32, 22, 32, 22)
                background = GradientDrawable().apply {
                    setColor(Color.rgb(30, 41, 59))
                    cornerRadius = 16f
                    setStroke(2, Color.rgb(59, 130, 246))
                }
                setOnClickListener {
                    launchVerificationActivity(OwnerBiometricActivity.MODE_BIOMETRIC)
                }
            }
            val bioLp = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply {
                topMargin = 18
            }
            card.addView(bioButton, bioLp)
        }

        if (deviceCredentialReady) {
            val recoverButton = TextView(this).apply {
                text = if (hasOwnerPin) {
                    "FORGOT PIN? RECOVER WITH DEVICE LOCK"
                } else {
                    "UNLOCK WITH DEVICE LOCK"
                }
                textSize = 14f
                setTextColor(Color.rgb(167, 243, 208))
                gravity = Gravity.CENTER
                setPadding(32, 22, 32, 22)
                background = GradientDrawable().apply {
                    setColor(Color.rgb(20, 42, 46))
                    cornerRadius = 16f
                    setStroke(2, Color.rgb(45, 212, 191))
                }
                setOnClickListener {
                    launchVerificationActivity(
                        OwnerBiometricActivity.MODE_DEVICE_CREDENTIAL_RECOVERY
                    )
                }
            }
            val recoverLp = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply {
                topMargin = 16
            }
            card.addView(recoverButton, recoverLp)
        }

        val cardLp = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT
        )
        layout.addView(card, cardLp)

        var windowFlags = WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            windowFlags = windowFlags or WindowManager.LayoutParams.FLAG_BLUR_BEHIND
        }

        val params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            windowFlags,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.CENTER
            softInputMode = WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                blurBehindRadius = 48
            }
        }

        windowManager.addView(layout, params)
        protectionView = layout
        isShowing = true
        Log.i(
            TAG,
            "Protection overlay state=ACTIVE (hasPin=$hasOwnerPin, biometric=$biometricReady, deviceCredential=$deviceCredentialReady)"
        )
    }

    private fun launchVerificationActivity(mode: String) {
        Log.i(TAG, "Launching OwnerBiometricActivity (mode=$mode)")
        protectionView?.visibility = View.GONE
        val authIntent = Intent(this, OwnerBiometricActivity::class.java)
            .putExtra(OwnerBiometricActivity.EXTRA_AUTH_MODE, mode)
            .addFlags(
                Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_HISTORY
            )
        startActivity(authIntent)
    }

    private fun completeOwnerVerification() {
        sendBroadcast(
            Intent(ACTION_OWNER_VERIFIED).setPackage(packageName)
        )
        stopSelf()
    }

    override fun onDestroy() {
        if (biometricReceiverRegistered) {
            try {
                unregisterReceiver(biometricCancelledReceiver)
            } catch (_: IllegalArgumentException) {
            }
            biometricReceiverRegistered = false
        }

        protectionView?.let {
            try {
                windowManager.removeView(it)
            } catch (_: IllegalArgumentException) {
                // The overlay may already have been removed.
            }
        }
        protectionView = null
        isShowing = false
        Log.i(TAG, "Protection overlay state=REMOVED")
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? {
        return null
    }
}
