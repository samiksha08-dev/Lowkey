package com.example.lowkey.ml

import android.content.Context
import android.util.Log
import com.example.lowkey.accelerometer.BehaviourRecord
import com.example.lowkey.tap.TapDatabaseHelper
import java.util.TreeMap
import java.util.concurrent.Executors
import java.util.concurrent.RejectedExecutionException
import java.util.concurrent.atomic.AtomicBoolean

class BehaviourWindowProcessor(
    context: Context,
    private val onInferenceResult: (
        Long,
        Long,
        LowkeyEnhancedBehaviourFeatures,
        LowkeyRfInferenceResult
    ) -> Unit = { _, _, _, _ -> }
) : AutoCloseable {

    companion object {
        private const val TAG = "LOWKEY_ML"
        private const val RF_TAG = "LOWKEY_RF"
        private const val WINDOW_SIZE_MS = 10_000L
        private const val WINDOW_GRACE_MS = 1_000L
        private const val MINIMUM_ACCELEROMETER_SAMPLES = 30
    }

    private val appContext = context.applicationContext

    private val executor = Executors.newSingleThreadExecutor { runnable ->
        Thread(runnable, "LOWKEY-Behaviour-ML")
    }

    private val closed = AtomicBoolean(false)

    private val accelerometerWindows =
        TreeMap<Long, MutableList<BehaviourRecord>>()

    private lateinit var tapDatabaseHelper: TapDatabaseHelper
    private lateinit var rfOnnxEngine: LowkeyRfOnnxEngine

    private var initializationFailed = false

    init {
        initializeProcessor()
    }

    private fun initializeProcessor() {
        executor.execute {
            try {
                tapDatabaseHelper = TapDatabaseHelper(appContext)
                rfOnnxEngine = LowkeyRfOnnxEngine(appContext)
                Log.i(
                    TAG,
                    "RF behaviour processor initialized (22 features, threshold=${rfOnnxEngine.threshold})"
                )
            } catch (e: Exception) {
                initializationFailed = true
                if (::tapDatabaseHelper.isInitialized) {
                    tapDatabaseHelper.close()
                }
                Log.e(TAG, "Failed to initialize RF behaviour processor", e)
            }
        }
    }

    fun onAccelerometerRecord(record: BehaviourRecord) {
        if (closed.get()) return

        try {
            executor.execute {
                if (closed.get() || initializationFailed) {
                    return@execute
                }
                collectRecord(record)
            }
        } catch (e: RejectedExecutionException) {
            Log.w(TAG, "Record ignored because processor is closing")
        }
    }

    private fun collectRecord(record: BehaviourRecord) {
        if (!record.x.isFinite() || !record.y.isFinite() || !record.z.isFinite()) {
            Log.w(TAG, "Invalid accelerometer sample ignored")
            return
        }

        val windowStart =
            Math.floorDiv(record.timestamp, WINDOW_SIZE_MS) * WINDOW_SIZE_MS

        accelerometerWindows
            .getOrPut(windowStart) { mutableListOf() }
            .add(record)

        val completedWindows = accelerometerWindows.keys
            .filter { start ->
                start + WINDOW_SIZE_MS + WINDOW_GRACE_MS <= record.timestamp
            }

        for (start in completedWindows) {
            val samples = accelerometerWindows.remove(start) ?: continue
            evaluateWindow(windowStart = start, records = samples)
        }
    }

    private fun evaluateWindow(
        windowStart: Long,
        records: List<BehaviourRecord>
    ) {
        val windowEnd = windowStart + WINDOW_SIZE_MS

        try {
            if (records.size < MINIMUM_ACCELEROMETER_SAMPLES) {
                Log.d(
                    TAG,
                    "Window [$windowStart, $windowEnd) skipped: insufficient accel samples=${records.size}"
                )
                return
            }

            val touchEvents = tapDatabaseHelper.getEventsBetween(
                startTimestamp = windowStart,
                endTimestamp = windowEnd
            )
            if (touchEvents.isEmpty()) {
                Log.d(
                    TAG,
                    "Window [$windowStart, $windowEnd) skipped: no tap or scroll activity"
                )
                return
            }

            val previousTapTimestamp =
                tapDatabaseHelper.getLastTapTimestampBefore(windowStart)

            val features = EnhancedFeatureCalculator.compute(
                touchEvents = touchEvents,
                previousTapTimestampMs = previousTapTimestamp,
                accelRecords = records,
                minimumAccelerometerSamples = rfOnnxEngine.minimumAccelerometerSamples
            )

            if (features == null) {
                Log.d(
                    TAG,
                    "Window [$windowStart, $windowEnd) skipped: ineligible after cleaning (accel=${records.size}, touch=${touchEvents.size})"
                )
                return
            }

            Log.i(
                RF_TAG,
                "Feature window generated [$windowStart, $windowEnd): " +
                    "taps=${features.tapCount.toInt()}, scrolls=${features.scrollCount.toInt()}, " +
                    "acc_samples=${features.accelerometerSampleCount}, " +
                    "mag_mean=${"%.4f".format(features.magnitudeMean)}, " +
                    "diff_abs_mean=${"%.5f".format(features.accMagnitudeDiffAbsMean)}, " +
                    "scroll_disp_mean=${"%.2f".format(features.scrollDisplacementMeanPx)}"
            )

            val result = rfOnnxEngine.predict(features)
            val predictionLabel = if (result.isSuspicious) "SUSPICIOUS" else "GENUINE"

            Log.i(
                RF_TAG,
                "Impostor probability=${"%.6f".format(result.impostorProbability)} " +
                    "(threshold=${result.threshold})"
            )
            Log.i(
                RF_TAG,
                "Prediction=$predictionLabel [$windowStart, $windowEnd)"
            )

            onInferenceResult(windowStart, windowEnd, features, result)
        } catch (e: Exception) {
            Log.e(TAG, "Failed to evaluate window starting at $windowStart", e)
        }
    }

    override fun close() {
        if (!closed.compareAndSet(false, true)) {
            return
        }

        try {
            executor.execute {
                accelerometerWindows.clear()
                if (::rfOnnxEngine.isInitialized) {
                    rfOnnxEngine.close()
                }
                if (::tapDatabaseHelper.isInitialized) {
                    tapDatabaseHelper.close()
                }
                Log.i(TAG, "Behaviour processor closed")
            }
            executor.shutdown()
        } catch (e: RejectedExecutionException) {
            Log.w(TAG, "Processor was already shutting down")
        }
    }
}
