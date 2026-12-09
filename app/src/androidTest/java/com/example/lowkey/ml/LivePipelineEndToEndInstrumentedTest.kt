package com.example.lowkey.ml

import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.example.lowkey.accelerometer.BehaviourRecord
import com.example.lowkey.security.SecurityManager
import com.example.lowkey.tap.TapDatabaseHelper
import com.example.lowkey.tap.TapEvent
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

@RunWith(AndroidJUnit4::class)
class LivePipelineEndToEndInstrumentedTest {

    @Test
    fun behaviourWindowProcessorComputes22FeaturesAndTriggersSuspiciousState() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val targetContext = instrumentation.targetContext
        val testContext = instrumentation.context

        val payloadText = testContext.assets
            .open("rf_onnx_parity_vectors.json")
            .bufferedReader()
            .use { it.readText() }
        val rawFixture = JSONObject(payloadText).getJSONObject("raw_window_fixture")
        val windowStart = rawFixture.getLong("window_start_ms")
        val windowEnd = rawFixture.getLong("window_end_ms")
        val expectedProb = rawFixture.getDouble("expected_python_probability")

        val db = TapDatabaseHelper(targetContext)
        val securityManager = SecurityManager()
        val latch = CountDownLatch(1)
        var capturedResult: LowkeyRfInferenceResult? = null
        var capturedFeatures: LowkeyEnhancedBehaviourFeatures? = null

        val processor = BehaviourWindowProcessor(targetContext) {
            _, _, features, result ->
            capturedFeatures = features
            capturedResult = result
            latch.countDown()
        }

        val prevTapMs = if (rawFixture.isNull("previous_tap_timestamp_ms")) {
            null
        } else {
            rawFixture.getLong("previous_tap_timestamp_ms")
        }

        try {
            if (prevTapMs != null) {
                db.insertTap(
                    TapEvent(
                        timestamp = prevTapMs,
                        xPosition = 0f,
                        yPosition = 0f,
                        durationMs = null,
                        eventType = "TAP"
                    )
                )
            }

            // Insert raw touch/scroll events for the test window (cleaned up in finally)
            val touchJson = rawFixture.getJSONArray("touch_events")
            for (i in 0 until touchJson.length()) {
                val obj = touchJson.getJSONObject(i)
                db.insertTap(
                    TapEvent(
                        timestamp = obj.getLong("timestamp"),
                        xPosition = if (obj.isNull("x_position")) null else obj.getDouble("x_position").toFloat(),
                        yPosition = if (obj.isNull("y_position")) null else obj.getDouble("y_position").toFloat(),
                        durationMs = if (obj.isNull("duration_ms")) null else obj.getLong("duration_ms"),
                        eventType = obj.getString("event_type"),
                        scrollDeltaX = if (obj.isNull("scroll_delta_x")) null else obj.getInt("scroll_delta_x"),
                        scrollDeltaY = if (obj.isNull("scroll_delta_y")) null else obj.getInt("scroll_delta_y")
                    )
                )
            }

            // Stream accelerometer samples into BehaviourWindowProcessor
            val accJson = rawFixture.getJSONArray("accelerometer_records")
            for (i in 0 until accJson.length()) {
                val obj = accJson.getJSONObject(i)
                processor.onAccelerometerRecord(
                    BehaviourRecord(
                        timestamp = obj.getLong("timestamp"),
                        x = obj.getDouble("x").toFloat(),
                        y = obj.getDouble("y").toFloat(),
                        z = obj.getDouble("z").toFloat(),
                        accuracy = obj.getInt("accuracy")
                    )
                )
            }

            // Push one sample past windowEnd + 1000ms grace to close and evaluate the 10s window
            processor.onAccelerometerRecord(
                BehaviourRecord(
                    timestamp = windowEnd + 1500L,
                    x = 0.0f,
                    y = 0.0f,
                    z = 9.81f,
                    accuracy = 3
                )
            )

            assertTrue("Timed out waiting for BehaviourWindowProcessor", latch.await(15, TimeUnit.SECONDS))
            assertNotNull(capturedFeatures)
            assertNotNull(capturedResult)

            val result = capturedResult!!
            assertEquals(expectedProb, result.impostorProbability, 1e-5)
            assertEquals(LowkeyRfOnnxEngine.FROZEN_THRESHOLD, result.threshold, 1e-12)
            assertTrue("Expected SUSPICIOUS prediction", result.isSuspicious)

            val state = securityManager.evaluateImpostorProbability(
                result.impostorProbability,
                result.threshold
            )
            assertEquals(SecurityManager.SecurityState.SUSPICIOUS, state)
        } finally {
            processor.close()
            val deleteFrom = prevTapMs ?: windowStart
            db.writableDatabase.delete(
                "tap_events",
                "timestamp >= ? AND timestamp < ?",
                arrayOf(deleteFrom.toString(), windowEnd.toString())
            )
            db.close()
        }
    }
}
