package com.example.lowkey.security

import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.RenderEffect
import android.graphics.Shader
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.provider.Settings
import android.text.InputFilter
import android.text.InputType
import android.util.Log
import android.view.Gravity
import android.view.KeyEvent
import android.view.View
import android.view.WindowManager
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import androidx.annotation.RequiresApi
import androidx.core.content.ContextCompat
import com.example.lowkey.tap.TapMonitoringService
import java.util.function.Consumer
import kotlin.math.roundToInt

class ProtectionOverlayService : Service() {

    companion object {
        private const val TAG = "LOWKEY_PROTECTION"

        // Sent when the owner successfully verifies and dismisses the overlay.
        const val ACTION_OWNER_VERIFIED = "com.example.lowkey.OWNER_VERIFIED"

        // Native cross-window blur radius (Android 12+) with a translucent dark navy tint.
        private const val BLUR_BEHIND_RADIUS_PX = 96
        private val OVERLAY_SCRIM_BLUR_ACTIVE = Color.argb(105, 7, 12, 18)

        // Subtle dark navy tint layered over the blurred screenshot ImageView.
        private val OVERLAY_SCRIM_SCREENSHOT_TINT = Color.argb(115, 7, 12, 18)

        // Safe privacy cover used if both native blur and screenshot capture are unavailable
        // (e.g., FLAG_SECURE windows, disabled Accessibility service, or capture failure).
        private val OVERLAY_SCRIM_SAFE_PRIVACY_COVER = Color.argb(242, 7, 12, 18)

        // Target ~30px blur radius adjusted for display density (e.g. ~78-90px at xxhdpi).
        private const val TARGET_BLUR_DP = 30f
        private const val SCREENSHOT_TIMEOUT_MS = 450L

        @Volatile
        var isShowing: Boolean = false
            private set
    }

    private lateinit var windowManager: WindowManager
    private val mainHandler = Handler(Looper.getMainLooper())

    private var protectionView: FrameLayout? = null
    private var backgroundImageView: ImageView? = null
    private var tintScrimView: View? = null
    private var overlayParams: WindowManager.LayoutParams? = null
    private var activeBlurredBitmap: Bitmap? = null

    private var biometricReceiverRegistered = false
    private var blurListener: Consumer<Boolean>? = null
    private var activationInProgress = false
    private var serviceDestroyed = false
    private var pendingTimeoutRunnable: Runnable? = null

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

        beginProtectionOverlayActivation()
    }

    override fun onStartCommand(
        intent: Intent?,
        flags: Int,
        startId: Int
    ): Int {
        if (protectionView != null) {
            protectionView?.visibility = View.VISIBLE
        } else if (!activationInProgress) {
            beginProtectionOverlayActivation()
        }
        return START_NOT_STICKY
    }

    private fun beginProtectionOverlayActivation() {
        if (protectionView != null || activationInProgress || serviceDestroyed) return

        if (!Settings.canDrawOverlays(this)) {
            Log.e(TAG, "Cannot show protection overlay: SYSTEM_ALERT_WINDOW permission missing")
            isShowing = false
            stopSelf()
            return
        }

        // Mark active immediately to prevent duplicate activations while a single
        // pre-overlay screenshot is being captured.
        isShowing = true

        val nativeBlurEnabled = isSystemBlurEnabled()
        if (nativeBlurEnabled || !TapMonitoringService.isScreenshotCaptureAvailable()) {
            showProtectionOverlay(capturedScreenshot = null, nativeBlurEnabled = nativeBlurEnabled)
            return
        }

        activationInProgress = true
        var settled = false

        val timeoutRunnable = Runnable {
            if (settled || serviceDestroyed) return@Runnable
            settled = true
            activationInProgress = false
            pendingTimeoutRunnable = null
            Log.w(TAG, "Screenshot fallback timed out; showing safe privacy cover")
            showProtectionOverlay(capturedScreenshot = null, nativeBlurEnabled = false)
        }
        pendingTimeoutRunnable = timeoutRunnable
        mainHandler.postDelayed(timeoutRunnable, SCREENSHOT_TIMEOUT_MS)

        // Capture a single screenshot BEFORE adding the overlay so the background
        // reflects the underlying screen rather than the overlay itself.
        TapMonitoringService.captureSingleScreenshot { screenshot ->
            mainHandler.removeCallbacks(timeoutRunnable)
            pendingTimeoutRunnable = null

            if (settled || serviceDestroyed) {
                screenshot?.recycle()
                return@captureSingleScreenshot
            }

            settled = true
            activationInProgress = false
            showProtectionOverlay(
                capturedScreenshot = screenshot,
                nativeBlurEnabled = isSystemBlurEnabled()
            )
        }
    }

    private fun showProtectionOverlay(
        capturedScreenshot: Bitmap?,
        nativeBlurEnabled: Boolean
    ) {
        if (protectionView != null || serviceDestroyed) {
            capturedScreenshot?.recycle()
            return
        }

        if (!Settings.canDrawOverlays(this)) {
            capturedScreenshot?.recycle()
            isShowing = false
            stopSelf()
            return
        }

        val hasOwnerPin = OwnerAuthManager.hasOwnerPin(this)
        val biometricReady = OwnerAuthManager.isFingerprintUnlockReady(this)
        val deviceCredentialReady = OwnerAuthManager.isDeviceCredentialAvailable(this)

        val root = FrameLayout(this).apply {
            isFocusableInTouchMode = true
            requestFocus()
            setOnKeyListener { _, keyCode, _ ->
                keyCode == KeyEvent.KEYCODE_BACK || keyCode == KeyEvent.KEYCODE_ESCAPE
            }
        }

        val bgImage = ImageView(this).apply {
            scaleType = ImageView.ScaleType.CENTER_CROP
            visibility = View.GONE
        }

        val tintScrim = View(this)

        var usingScreenshotBlur = false
        if (!nativeBlurEnabled && capturedScreenshot != null) {
            usingScreenshotBlur = applyBlurredScreenshot(bgImage, capturedScreenshot)
        } else {
            capturedScreenshot?.recycle()
        }

        when {
            nativeBlurEnabled -> {
                bgImage.visibility = View.GONE
                tintScrim.setBackgroundColor(OVERLAY_SCRIM_BLUR_ACTIVE)
            }
            usingScreenshotBlur -> {
                bgImage.visibility = View.VISIBLE
                tintScrim.setBackgroundColor(OVERLAY_SCRIM_SCREENSHOT_TINT)
            }
            else -> {
                bgImage.visibility = View.GONE
                tintScrim.setBackgroundColor(OVERLAY_SCRIM_SAFE_PRIVACY_COVER)
            }
        }

        val cardContainer = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding(56, 56, 56, 56)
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
        cardContainer.addView(card, cardLp)

        val matchParent = FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT,
            FrameLayout.LayoutParams.MATCH_PARENT
        )
        root.addView(bgImage, matchParent)
        root.addView(tintScrim, matchParent)
        root.addView(cardContainer, matchParent)

        var windowFlags = WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S && nativeBlurEnabled) {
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
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                layoutInDisplayCutoutMode =
                    WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                blurBehindRadius = if (nativeBlurEnabled) BLUR_BEHIND_RADIUS_PX else 0
            }
        }

        windowManager.addView(root, params)
        protectionView = root
        backgroundImageView = bgImage
        tintScrimView = tintScrim
        overlayParams = params
        isShowing = true

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            registerBlurAvailabilityListener()
        }

        Log.i(
            TAG,
            "Protection overlay state=ACTIVE (hasPin=$hasOwnerPin, biometric=$biometricReady, deviceCredential=$deviceCredentialReady, nativeBlur=$nativeBlurEnabled, screenshotBlur=$usingScreenshotBlur)"
        )
    }

    private fun applyBlurredScreenshot(imageView: ImageView, sourceBitmap: Bitmap): Boolean {
        return try {
            val density = resources.displayMetrics.density.coerceAtLeast(1f)
            val fullScreenBlurPx = (TARGET_BLUR_DP * density).coerceIn(25f, 105f)

            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                // Downscale to half resolution for low memory & smooth RenderEffect blur.
                val scale = 0.5f
                val targetW = (sourceBitmap.width * scale).roundToInt().coerceAtLeast(1)
                val targetH = (sourceBitmap.height * scale).roundToInt().coerceAtLeast(1)
                val displayBitmap = Bitmap.createScaledBitmap(sourceBitmap, targetW, targetH, true)
                if (displayBitmap !== sourceBitmap) {
                    sourceBitmap.recycle()
                }
                activeBlurredBitmap = displayBitmap
                val effectRadius = fullScreenBlurPx.coerceIn(25f, 105f)
                imageView.setImageBitmap(displayBitmap)
                applyRenderEffectBlur(imageView, effectRadius)
                true
            } else {
                // Android 11 software Gaussian-approximation blur fallback on 1/4-scaled bitmap.
                val scale = 0.25f
                val targetW = (sourceBitmap.width * scale).roundToInt().coerceAtLeast(1)
                val targetH = (sourceBitmap.height * scale).roundToInt().coerceAtLeast(1)
                val smallBitmap = Bitmap.createScaledBitmap(sourceBitmap, targetW, targetH, true)
                if (smallBitmap !== sourceBitmap) {
                    sourceBitmap.recycle()
                }
                val blurRadius = (fullScreenBlurPx * scale).roundToInt().coerceIn(8, 28)
                val blurredBitmap = gaussianBoxBlur(smallBitmap, blurRadius)
                if (blurredBitmap !== smallBitmap) {
                    smallBitmap.recycle()
                }
                activeBlurredBitmap = blurredBitmap
                imageView.setImageBitmap(blurredBitmap)
                true
            }
        } catch (e: Exception) {
            Log.w(TAG, "Failed to prepare blurred screenshot: ${e.javaClass.simpleName}")
            sourceBitmap.recycle()
            releaseBlurredBitmap()
            false
        }
    }

    @RequiresApi(Build.VERSION_CODES.S)
    private fun applyRenderEffectBlur(imageView: ImageView, radiusPx: Float) {
        imageView.setRenderEffect(
            RenderEffect.createBlurEffect(radiusPx, radiusPx, Shader.TileMode.CLAMP)
        )
    }

    /**
     * Three-pass separable box blur approximating a Gaussian blur on ARGB_8888 bitmaps.
     */
    private fun gaussianBoxBlur(source: Bitmap, radius: Int): Bitmap {
        val w = source.width
        val h = source.height
        if (w <= 1 || h <= 1 || radius <= 0) return source

        val pixels = IntArray(w * h)
        val temp = IntArray(w * h)
        source.getPixels(pixels, 0, w, 0, 0, w, h)

        val windowSize = 2 * radius + 1

        repeat(3) {
            // Horizontal pass
            for (y in 0 until h) {
                val rowOffset = y * w
                var rSum = 0
                var gSum = 0
                var bSum = 0

                for (k in -radius..radius) {
                    val px = pixels[rowOffset + k.coerceIn(0, w - 1)]
                    rSum += (px shr 16) and 0xFF
                    gSum += (px shr 8) and 0xFF
                    bSum += px and 0xFF
                }

                for (x in 0 until w) {
                    temp[rowOffset + x] =
                        (0xFF shl 24) or
                            ((rSum / windowSize) shl 16) or
                            ((gSum / windowSize) shl 8) or
                            (bSum / windowSize)

                    val removeIdx = rowOffset + (x - radius).coerceIn(0, w - 1)
                    val addIdx = rowOffset + (x + radius + 1).coerceIn(0, w - 1)

                    val pOut = pixels[removeIdx]
                    val pIn = pixels[addIdx]

                    rSum += ((pIn shr 16) and 0xFF) - ((pOut shr 16) and 0xFF)
                    gSum += ((pIn shr 8) and 0xFF) - ((pOut shr 8) and 0xFF)
                    bSum += (pIn and 0xFF) - (pOut and 0xFF)
                }
            }

            // Vertical pass
            for (x in 0 until w) {
                var rSum = 0
                var gSum = 0
                var bSum = 0

                for (k in -radius..radius) {
                    val px = temp[k.coerceIn(0, h - 1) * w + x]
                    rSum += (px shr 16) and 0xFF
                    gSum += (px shr 8) and 0xFF
                    bSum += px and 0xFF
                }

                for (y in 0 until h) {
                    pixels[y * w + x] =
                        (0xFF shl 24) or
                            ((rSum / windowSize) shl 16) or
                            ((gSum / windowSize) shl 8) or
                            (bSum / windowSize)

                    val removeIdx = (y - radius).coerceIn(0, h - 1) * w + x
                    val addIdx = (y + radius + 1).coerceIn(0, h - 1) * w + x

                    val pOut = temp[removeIdx]
                    val pIn = temp[addIdx]

                    rSum += ((pIn shr 16) and 0xFF) - ((pOut shr 16) and 0xFF)
                    gSum += ((pIn shr 8) and 0xFF) - ((pOut shr 8) and 0xFF)
                    bSum += (pIn and 0xFF) - (pOut and 0xFF)
                }
            }
        }

        return Bitmap.createBitmap(pixels, w, h, Bitmap.Config.ARGB_8888)
    }

    private fun isSystemBlurEnabled(): Boolean {
        return Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
            windowManager.isCrossWindowBlurEnabled
    }

    @RequiresApi(Build.VERSION_CODES.S)
    private fun registerBlurAvailabilityListener() {
        if (blurListener != null) return
        val listener = Consumer<Boolean> { enabled ->
            applyBlurAndScrimState(enabled)
        }
        blurListener = listener
        windowManager.addCrossWindowBlurEnabledListener(listener)
    }

    @RequiresApi(Build.VERSION_CODES.S)
    private fun applyBlurAndScrimState(blurEnabled: Boolean) {
        val view = protectionView ?: return
        val params = overlayParams ?: return
        val bgImage = backgroundImageView
        val tintScrim = tintScrimView

        if (blurEnabled) {
            bgImage?.visibility = View.GONE
            releaseBlurredBitmap()
            tintScrim?.setBackgroundColor(OVERLAY_SCRIM_BLUR_ACTIVE)
            params.flags = params.flags or WindowManager.LayoutParams.FLAG_BLUR_BEHIND
            params.blurBehindRadius = BLUR_BEHIND_RADIUS_PX
        } else {
            params.flags = params.flags and WindowManager.LayoutParams.FLAG_BLUR_BEHIND.inv()
            params.blurBehindRadius = 0
            if (activeBlurredBitmap != null) {
                bgImage?.visibility = View.VISIBLE
                tintScrim?.setBackgroundColor(OVERLAY_SCRIM_SCREENSHOT_TINT)
            } else {
                bgImage?.visibility = View.GONE
                tintScrim?.setBackgroundColor(OVERLAY_SCRIM_SAFE_PRIVACY_COVER)
            }
        }
        try {
            windowManager.updateViewLayout(view, params)
        } catch (_: IllegalArgumentException) {
            // View may have already been detached.
        }
    }

    private fun releaseBlurredBitmap() {
        backgroundImageView?.let { imageView ->
            imageView.setImageDrawable(null)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                imageView.setRenderEffect(null)
            }
        }
        activeBlurredBitmap?.let { bitmap ->
            if (!bitmap.isRecycled) {
                bitmap.recycle()
            }
        }
        activeBlurredBitmap = null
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
        serviceDestroyed = true
        pendingTimeoutRunnable?.let { mainHandler.removeCallbacks(it) }
        pendingTimeoutRunnable = null
        activationInProgress = false

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            blurListener?.let { listener ->
                try {
                    windowManager.removeCrossWindowBlurEnabledListener(listener)
                } catch (_: IllegalArgumentException) {
                }
            }
            blurListener = null
        }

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
        releaseBlurredBitmap()
        protectionView = null
        backgroundImageView = null
        tintScrimView = null
        overlayParams = null
        isShowing = false
        Log.i(TAG, "Protection overlay state=REMOVED")
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? {
        return null
    }
}
