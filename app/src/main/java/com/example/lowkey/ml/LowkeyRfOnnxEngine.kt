package com.example.lowkey.ml

import android.content.Context
import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import org.json.JSONObject
import kotlin.math.abs

data class LowkeyEnhancedBehaviourFeatures(
    val tapCount: Double,
    val scrollCount: Double,
    val magnitudeMean: Double,
    val magnitudeStd: Double,
    val magnitudeMin: Double,
    val magnitudeMax: Double,
    val magnitudeRms: Double,
    val tapIntertapMeanMs: Double,
    val tapIntertapCv: Double,
    val tapDurationMeanMs: Double,
    val tapSpatialDispersionPx: Double,
    val scrollDurationMeanMs: Double,
    val scrollDisplacementMeanPx: Double,
    val scrollDisplacementStdPx: Double,
    val scrollSpeedMeanPxS: Double,
    val scrollVerticalRatioMean: Double,
    val xStd: Double,
    val yStd: Double,
    val zStd: Double,
    val dynamicAccelRms: Double,
    val accMagnitudeDiffAbsMean: Double,
    val accJerkRms: Double,
    val accelerometerSampleCount: Int
) {
    fun toFloatArray(): FloatArray {
        return floatArrayOf(
            tapCount.toFloat(),
            scrollCount.toFloat(),
            magnitudeMean.toFloat(),
            magnitudeStd.toFloat(),
            magnitudeMin.toFloat(),
            magnitudeMax.toFloat(),
            magnitudeRms.toFloat(),
            tapIntertapMeanMs.toFloat(),
            tapIntertapCv.toFloat(),
            tapDurationMeanMs.toFloat(),
            tapSpatialDispersionPx.toFloat(),
            scrollDurationMeanMs.toFloat(),
            scrollDisplacementMeanPx.toFloat(),
            scrollDisplacementStdPx.toFloat(),
            scrollSpeedMeanPxS.toFloat(),
            scrollVerticalRatioMean.toFloat(),
            xStd.toFloat(),
            yStd.toFloat(),
            zStd.toFloat(),
            dynamicAccelRms.toFloat(),
            accMagnitudeDiffAbsMean.toFloat(),
            accJerkRms.toFloat()
        )
    }
}

data class LowkeyRfInferenceResult(
    val impostorProbability: Double,
    val threshold: Double,
    val isSuspicious: Boolean
)

/**
 * ONNX Runtime inference engine for the separate 22-feature multi-participant
 * Random Forest candidate (`lowkey_model_b_rf_multi_participant.onnx`).
 * Leaves the existing Isolation Forest (`LowkeyOnnxEngine`) completely untouched.
 */
class LowkeyRfOnnxEngine(context: Context) : AutoCloseable {

    companion object {
        private const val MODEL_FILE = "lowkey_model_b_rf_multi_participant.onnx"
        private const val METADATA_FILE = "lowkey_model_b_rf_onnx_metadata.json"
        private const val EXPECTED_INPUT_NAME = "features"
        private const val EXPECTED_OUTPUT_NAME = "impostor_probability"
        private const val FEATURE_COUNT = 22
        const val FROZEN_THRESHOLD = 0.7421402995903369

        val EXPECTED_FEATURES = listOf(
            "tap_count",
            "scroll_count",
            "magnitude_mean",
            "magnitude_std",
            "magnitude_min",
            "magnitude_max",
            "magnitude_rms",
            "tap_intertap_mean_ms",
            "tap_intertap_cv",
            "tap_duration_mean_ms",
            "tap_spatial_dispersion_px",
            "scroll_duration_mean_ms",
            "scroll_displacement_mean_px",
            "scroll_displacement_std_px",
            "scroll_speed_mean_px_s",
            "scroll_vertical_ratio_mean",
            "x_std",
            "y_std",
            "z_std",
            "dynamic_accel_rms",
            "acc_magnitude_diff_abs_mean",
            "acc_jerk_rms"
        )
    }

    private val environment: OrtEnvironment = OrtEnvironment.getEnvironment()
    private val session: OrtSession
    private val featureNames: List<String>
    val threshold: Double
    val minimumAccelerometerSamples: Int
    private val inputName: String
    private val outputName: String

    init {
        val appContext = context.applicationContext
        val metadataText = appContext.assets
            .open(METADATA_FILE)
            .bufferedReader()
            .use { it.readText() }

        val metadata = JSONObject(metadataText)
        val featureArray = metadata.getJSONArray("features")
        featureNames = List(featureArray.length()) { index ->
            featureArray.getString(index)
        }
        require(featureNames.size == FEATURE_COUNT && featureNames == EXPECTED_FEATURES) {
            "Incorrect LOWKEY RF model feature order"
        }

        threshold = metadata.getDouble("impostor_probability_threshold")
        require(threshold.isFinite() && abs(threshold - FROZEN_THRESHOLD) < 1e-12) {
            "Unexpected frozen RF threshold: $threshold"
        }

        minimumAccelerometerSamples = metadata.getInt("minimum_accelerometer_samples")
        require(minimumAccelerometerSamples >= 1) {
            "Invalid minimum accelerometer samples"
        }

        val modelBytes = appContext.assets
            .open(MODEL_FILE)
            .use { it.readBytes() }

        val loadedSession = environment.createSession(modelBytes)
        val inputNames = loadedSession.inputNames
        val outputNames = loadedSession.outputNames
        if (
            inputNames.size != 1 ||
            outputNames.size != 1 ||
            inputNames.first() != EXPECTED_INPUT_NAME ||
            outputNames.first() != EXPECTED_OUTPUT_NAME
        ) {
            loadedSession.close()
            throw IllegalStateException("LOWKEY RF ONNX input/output mismatch")
        }

        session = loadedSession
        inputName = inputNames.first()
        outputName = outputNames.first()
    }

    @Synchronized
    fun predict(features: LowkeyEnhancedBehaviourFeatures): LowkeyRfInferenceResult {
        require(features.accelerometerSampleCount >= minimumAccelerometerSamples) {
            "Insufficient accelerometer samples: ${features.accelerometerSampleCount}"
        }
        require(features.tapCount >= 0.0 && features.scrollCount >= 0.0) {
            "Invalid touch counts"
        }
        require(features.tapCount > 0.0 || features.scrollCount > 0.0) {
            "No touch activity available"
        }

        val rawFloatArray = features.toFloatArray()
        require(rawFloatArray.size == FEATURE_COUNT && rawFloatArray.all { it.isFinite() }) {
            "Non-finite or malformed 22-feature vector"
        }

        return predictRawVector(rawFloatArray)
    }

    @Synchronized
    fun predictRawVector(rawFloatArray: FloatArray): LowkeyRfInferenceResult {
        require(rawFloatArray.size == FEATURE_COUNT && rawFloatArray.all { it.isFinite() }) {
            "Feature vector must contain $FEATURE_COUNT finite floats"
        }

        val inputData = arrayOf(rawFloatArray)
        OnnxTensor.createTensor(environment, inputData).use { inputTensor ->
            session.run(mapOf(inputName to inputTensor)).use { result ->
                val output = result
                    .get(outputName)
                    .orElseThrow { IllegalStateException("RF ONNX probability missing") }
                val probability = extractFirstProbability(output.value)
                require(probability.isFinite()) {
                    "Invalid RF impostor probability: $probability"
                }
                val isSuspicious = probability >= threshold
                return LowkeyRfInferenceResult(
                    impostorProbability = probability,
                    threshold = threshold,
                    isSuspicious = isSuspicious
                )
            }
        }
    }

    private fun extractFirstProbability(value: Any): Double {
        return when (value) {
            is Number -> value.toDouble()
            is FloatArray -> value.firstOrNull()?.toDouble() ?: error("Empty ONNX output")
            is DoubleArray -> value.firstOrNull() ?: error("Empty ONNX output")
            is Array<*> -> extractFirstProbability(value.firstOrNull() ?: error("Empty ONNX output"))
            else -> error("Unsupported ONNX output: ${value.javaClass.name}")
        }
    }

    @Synchronized
    override fun close() {
        session.close()
    }
}
