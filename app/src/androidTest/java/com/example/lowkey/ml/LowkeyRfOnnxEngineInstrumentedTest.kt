package com.example.lowkey.ml

import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.example.lowkey.accelerometer.BehaviourRecord
import com.example.lowkey.security.SecurityManager
import com.example.lowkey.tap.TapEvent
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import kotlin.math.abs

@RunWith(AndroidJUnit4::class)
class LowkeyRfOnnxEngineInstrumentedTest {

    @Test
    fun rfOnnxMatchesPythonParityAndStickySecurityManager() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val targetContext = instrumentation.targetContext
        val testContext = instrumentation.context

        val payloadText = testContext.assets
            .open("rf_onnx_parity_vectors.json")
            .bufferedReader()
            .use { it.readText() }
        val payload = JSONObject(payloadText)

        val expectedThreshold = payload.getDouble("threshold")
        val vectors = payload.getJSONArray("vectors")
        assertTrue("Expected parity test vectors", vectors.length() >= 40)

        val engine = LowkeyRfOnnxEngine(targetContext)
        try {
            assertEquals(expectedThreshold, engine.threshold, 1e-12)

            var maxAbsDiff = 0.0
            var mismatches = 0
            for (i in 0 until vectors.length()) {
                val item = vectors.getJSONObject(i)
                val featArr = item.getJSONArray("features")
                val vec = FloatArray(featArr.length()) { idx ->
                    featArr.getDouble(idx).toFloat()
                }
                val expectedProb = item.getDouble("python_impostor_probability")
                val expectedSuspicious = item.getBoolean("expected_suspicious")

                val res = engine.predictRawVector(vec)
                val diff = abs(res.impostorProbability - expectedProb)
                if (diff > maxAbsDiff) {
                    maxAbsDiff = diff
                }
                if (res.isSuspicious != expectedSuspicious) {
                    mismatches++
                }
            }

            println("RF ONNX PARITY: vectors=${vectors.length()}, maxAbsDiff=$maxAbsDiff, mismatches=$mismatches")
            assertTrue("Max Python-ONNX probability diff too high: $maxAbsDiff", maxAbsDiff < 1e-5)
            assertEquals("Threshold classification mismatches must be 0", 0, mismatches)

            // Verify raw 22-feature calculation parity on real raw events (P05 dev window)
            val rawFixture = payload.getJSONObject("raw_window_fixture")
            val prevTapMs = if (rawFixture.isNull("previous_tap_timestamp_ms")) {
                null
            } else {
                rawFixture.getLong("previous_tap_timestamp_ms")
            }

            val touchJson = rawFixture.getJSONArray("touch_events")
            val touchEvents = List(touchJson.length()) { idx ->
                val obj = touchJson.getJSONObject(idx)
                TapEvent(
                    timestamp = obj.getLong("timestamp"),
                    xPosition = if (obj.isNull("x_position")) null else obj.getDouble("x_position").toFloat(),
                    yPosition = if (obj.isNull("y_position")) null else obj.getDouble("y_position").toFloat(),
                    durationMs = if (obj.isNull("duration_ms")) null else obj.getLong("duration_ms"),
                    eventType = obj.getString("event_type"),
                    scrollDeltaX = if (obj.isNull("scroll_delta_x")) null else obj.getInt("scroll_delta_x"),
                    scrollDeltaY = if (obj.isNull("scroll_delta_y")) null else obj.getInt("scroll_delta_y")
                )
            }

            val accJson = rawFixture.getJSONArray("accelerometer_records")
            val accRecords = List(accJson.length()) { idx ->
                val obj = accJson.getJSONObject(idx)
                BehaviourRecord(
                    timestamp = obj.getLong("timestamp"),
                    x = obj.getDouble("x").toFloat(),
                    y = obj.getDouble("y").toFloat(),
                    z = obj.getDouble("z").toFloat(),
                    accuracy = obj.getInt("accuracy")
                )
            }

            val computed = EnhancedFeatureCalculator.compute(
                touchEvents = touchEvents,
                previousTapTimestampMs = prevTapMs,
                accelRecords = accRecords,
                minimumAccelerometerSamples = engine.minimumAccelerometerSamples
            )
            assertNotNull("Raw fixture window must be eligible", computed)
            val features = computed!!

            val expFeatures = rawFixture.getJSONObject("expected_features")
            val computedFloats = features.toFloatArray()
            for (idx in LowkeyRfOnnxEngine.EXPECTED_FEATURES.indices) {
                val name = LowkeyRfOnnxEngine.EXPECTED_FEATURES[idx]
                val expectedVal = expFeatures.getDouble(name)
                val actualVal = computedFloats[idx].toDouble()
                assertEquals("Feature mismatch for $name", expectedVal, actualVal, 1e-3 + abs(expectedVal) * 1e-4)
            }

            val rawRes = engine.predict(features)
            val expRawProb = rawFixture.getDouble("expected_python_probability")
            assertEquals(expRawProb, rawRes.impostorProbability, 1e-5)
            assertEquals(rawFixture.getBoolean("expected_suspicious"), rawRes.isSuspicious)

            // Verify SecurityManager sticky lock behavior
            val sec = SecurityManager()
            assertEquals(
                SecurityManager.SecurityState.GENUINE,
                sec.evaluateImpostorProbability(0.20)
            )
            assertFalse(sec.isProtectionActive())
            assertEquals(
                SecurityManager.SecurityState.SUSPICIOUS,
                sec.evaluateImpostorProbability(expectedThreshold)
            )
            assertTrue(sec.isProtectionActive())
            // Later genuine window must NOT dismiss protection
            assertEquals(
                SecurityManager.SecurityState.SUSPICIOUS,
                sec.evaluateImpostorProbability(0.05)
            )
            assertTrue(sec.isProtectionActive())
            sec.reset()
            assertFalse(sec.isProtectionActive())
            assertEquals(
                SecurityManager.SecurityState.GENUINE,
                sec.evaluateImpostorProbability(0.05)
            )
        } finally {
            engine.close()
        }
    }
}
