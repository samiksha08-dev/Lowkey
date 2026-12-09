package com.example.lowkey.ml

import com.example.lowkey.accelerometer.BehaviourRecord
import com.example.lowkey.tap.TapEvent
import kotlin.math.abs
import kotlin.math.hypot
import kotlin.math.sqrt

/**
 * Exact Kotlin port of `enhanced_feature_engineering.py` for 10-second windows.
 *
 * Produces the exact 22 features expected by `LowkeyRfOnnxEngine`:
 * - Original 7 features: tap_count, scroll_count, magnitude_mean/std/min/max/rms
 * - Tap dynamics (4): tap_intertap_mean_ms, tap_intertap_cv, tap_duration_mean_ms,
 *   tap_spatial_dispersion_px
 * - Scroll dynamics (5): scroll_duration_mean_ms, scroll_displacement_mean_px,
 *   scroll_displacement_std_px, scroll_speed_mean_px_s, scroll_vertical_ratio_mean
 * - Motion dynamics (6): x_std, y_std, z_std, dynamic_accel_rms,
 *   acc_magnitude_diff_abs_mean, acc_jerk_rms
 */
object EnhancedFeatureCalculator {

    private const val WINDOW_SECONDS = 10L
    private const val WINDOW_MS = WINDOW_SECONDS * 1000L
    private const val MIN_JERK_DT_SECONDS = 0.005
    private const val MAX_JERK_DT_SECONDS = 1.0

    fun compute(
        touchEvents: List<TapEvent>,
        previousTapTimestampMs: Long?,
        accelRecords: List<BehaviourRecord>,
        minimumAccelerometerSamples: Int = 30
    ): LowkeyEnhancedBehaviourFeatures? {
        // 1. Clean & sort accelerometer records matching data_cleaning.clean_accelerometer
        val seenAccel = HashSet<BehaviourRecord>(accelRecords.size)
        val cleanAccel = ArrayList<BehaviourRecord>(accelRecords.size)
        for (rec in accelRecords) {
            val fx = rec.x.toDouble()
            val fy = rec.y.toDouble()
            val fz = rec.z.toDouble()
            if (fx.isFinite() && fy.isFinite() && fz.isFinite() && seenAccel.add(rec)) {
                cleanAccel.add(rec)
            }
        }
        cleanAccel.sortBy { it.timestamp }

        val accCount = cleanAccel.size
        if (accCount < minimumAccelerometerSamples) {
            return null
        }

        // 2. Sort touch events chronologically (matching data_cleaning.clean_tap_scroll)
        val sortedEvents = touchEvents.sortedBy { it.timestamp }
        val taps = ArrayList<TapEvent>()
        val scrolls = ArrayList<TapEvent>()
        for (ev in sortedEvents) {
            when (ev.eventType.trim().uppercase()) {
                "TAP" -> taps.add(ev)
                "SCROLL" -> scrolls.add(ev)
            }
        }

        if (taps.isEmpty() && scrolls.isEmpty()) {
            return null
        }

        // 3. Tap features
        val tapCount = taps.size.toDouble()
        val tapDurations = ArrayList<Double>()
        val tapXs = ArrayList<Double>()
        val tapYs = ArrayList<Double>()
        val tapIntervals = ArrayList<Double>()

        var prevTapTs: Long? = previousTapTimestampMs
        for (tap in taps) {
            tap.durationMs?.let { dur ->
                tapDurations.add(dur.toDouble())
            }
            tap.xPosition?.let { x ->
                val dx = x.toDouble()
                if (dx.isFinite()) tapXs.add(dx)
            }
            tap.yPosition?.let { y ->
                val dy = y.toDouble()
                if (dy.isFinite()) tapYs.add(dy)
            }
            val prev = prevTapTs
            if (prev != null) {
                val dt = (tap.timestamp - prev).toDouble()
                if (dt > 0.0 && dt <= WINDOW_MS.toDouble()) {
                    tapIntervals.add(dt)
                }
            }
            prevTapTs = tap.timestamp
        }

        val tapDurationMeanMs = meanOrZero(tapDurations)
        val tapXStd = stdDdof0OrZero(tapXs)
        val tapYStd = stdDdof0OrZero(tapYs)
        val tapSpatialDispersionPx = sqrt(tapXStd * tapXStd + tapYStd * tapYStd)

        val tapIntertapMeanMs = meanOrZero(tapIntervals)
        val tapIntertapStdMs = stdDdof1OrNull(tapIntervals)
        val tapIntertapCv = if (tapIntertapStdMs != null && tapIntertapMeanMs != 0.0) {
            tapIntertapStdMs / tapIntertapMeanMs
        } else {
            0.0
        }

        // 4. Scroll features
        val scrollCount = scrolls.size.toDouble()
        val scrollDurations = ArrayList<Double>()
        val scrollDisplacements = ArrayList<Double>()
        val scrollSpeeds = ArrayList<Double>()
        val scrollVerticalRatios = ArrayList<Double>()

        for (scroll in scrolls) {
            val durSec = scroll.durationMs?.let { dur ->
                val d = dur.toDouble()
                scrollDurations.add(d)
                d / 1000.0
            }
            val dx = scroll.scrollDeltaX?.toDouble()
            val dy = scroll.scrollDeltaY?.toDouble()
            if (dx != null && dy != null && dx.isFinite() && dy.isFinite()) {
                val disp = hypot(dx, dy)
                scrollDisplacements.add(disp)
                if (durSec != null && durSec > 0.0) {
                    scrollSpeeds.add(disp / durSec)
                }
                val absTotal = abs(dx) + abs(dy)
                if (absTotal > 0.0) {
                    scrollVerticalRatios.add(abs(dy) / absTotal)
                }
            }
        }

        val scrollDurationMeanMs = meanOrZero(scrollDurations)
        val scrollDisplacementMeanPx = meanOrZero(scrollDisplacements)
        val scrollDisplacementStdPx = stdDdof0OrZero(scrollDisplacements)
        val scrollSpeedMeanPxS = meanOrZero(scrollSpeeds)
        val scrollVerticalRatioMean = meanOrZero(scrollVerticalRatios)

        // 5. Accelerometer features
        val xs = DoubleArray(accCount)
        val ys = DoubleArray(accCount)
        val zs = DoubleArray(accCount)
        val mags = DoubleArray(accCount)

        var sumX = 0.0
        var sumY = 0.0
        var sumZ = 0.0
        var sumMag = 0.0
        var sumMagSq = 0.0
        var minMag = Double.POSITIVE_INFINITY
        var maxMag = Double.NEGATIVE_INFINITY

        for (i in 0 until accCount) {
            val rec = cleanAccel[i]
            val x = rec.x.toDouble()
            val y = rec.y.toDouble()
            val z = rec.z.toDouble()
            val mag = sqrt(x * x + y * y + z * z)

            xs[i] = x
            ys[i] = y
            zs[i] = z
            mags[i] = mag

            sumX += x
            sumY += y
            sumZ += z
            sumMag += mag
            sumMagSq += mag * mag
            if (mag < minMag) minMag = mag
            if (mag > maxMag) maxMag = mag
        }

        val meanX = sumX / accCount
        val meanY = sumY / accCount
        val meanZ = sumZ / accCount
        val magMean = sumMag / accCount
        val magRms = sqrt(sumMagSq / accCount)

        var sqDiffX = 0.0
        var sqDiffY = 0.0
        var sqDiffZ = 0.0
        var sqDiffMag = 0.0
        var dynSqSum = 0.0

        for (i in 0 until accCount) {
            val dx = xs[i] - meanX
            val dy = ys[i] - meanY
            val dz = zs[i] - meanZ
            val dm = mags[i] - magMean

            sqDiffX += dx * dx
            sqDiffY += dy * dy
            sqDiffZ += dz * dz
            sqDiffMag += dm * dm
            dynSqSum += dx * dx + dy * dy + dz * dz
        }

        val xStd = sqrt(sqDiffX / (accCount - 1))
        val yStd = sqrt(sqDiffY / (accCount - 1))
        val zStd = sqrt(sqDiffZ / (accCount - 1))
        val magStd = sqrt(sqDiffMag / (accCount - 1))
        val dynamicAccelRms = sqrt(dynSqSum / accCount)

        var diffAbsSum = 0.0
        var diffCount = 0
        var jerkSqSum = 0.0
        var jerkCount = 0

        for (i in 1 until accCount) {
            diffAbsSum += abs(mags[i] - mags[i - 1])
            diffCount++

            val dtSec = (cleanAccel[i].timestamp - cleanAccel[i - 1].timestamp).toDouble() / 1000.0
            if (dtSec in MIN_JERK_DT_SECONDS..MAX_JERK_DT_SECONDS) {
                val ddx = xs[i] - xs[i - 1]
                val ddy = ys[i] - ys[i - 1]
                val ddz = zs[i] - zs[i - 1]
                val jerkSq = (ddx * ddx + ddy * ddy + ddz * ddz) / (dtSec * dtSec)
                if (jerkSq.isFinite()) {
                    jerkSqSum += jerkSq
                    jerkCount++
                }
            }
        }

        if (diffCount == 0 || jerkCount == 0) {
            // Matches enhanced_feature_engineering.py: NaN accel stats fail is_eligible
            return null
        }

        val accMagnitudeDiffAbsMean = diffAbsSum / diffCount
        val accJerkRms = sqrt(jerkSqSum / jerkCount)

        val candidate = LowkeyEnhancedBehaviourFeatures(
            tapCount = tapCount,
            scrollCount = scrollCount,
            magnitudeMean = magMean,
            magnitudeStd = magStd,
            magnitudeMin = minMag,
            magnitudeMax = maxMag,
            magnitudeRms = magRms,
            tapIntertapMeanMs = tapIntertapMeanMs,
            tapIntertapCv = tapIntertapCv,
            tapDurationMeanMs = tapDurationMeanMs,
            tapSpatialDispersionPx = tapSpatialDispersionPx,
            scrollDurationMeanMs = scrollDurationMeanMs,
            scrollDisplacementMeanPx = scrollDisplacementMeanPx,
            scrollDisplacementStdPx = scrollDisplacementStdPx,
            scrollSpeedMeanPxS = scrollSpeedMeanPxS,
            scrollVerticalRatioMean = scrollVerticalRatioMean,
            xStd = xStd,
            yStd = yStd,
            zStd = zStd,
            dynamicAccelRms = dynamicAccelRms,
            accMagnitudeDiffAbsMean = accMagnitudeDiffAbsMean,
            accJerkRms = accJerkRms,
            accelerometerSampleCount = accCount
        )

        return if (candidate.toFloatArray().all { it.isFinite() }) candidate else null
    }

    private fun meanOrZero(values: List<Double>): Double {
        if (values.isEmpty()) return 0.0
        var sum = 0.0
        for (v in values) sum += v
        return sum / values.size
    }

    private fun stdDdof0OrZero(values: List<Double>): Double {
        if (values.size <= 1) return 0.0
        val mean = meanOrZero(values)
        var sq = 0.0
        for (v in values) {
            val d = v - mean
            sq += d * d
        }
        return sqrt(sq / values.size)
    }

    private fun stdDdof1OrNull(values: List<Double>): Double? {
        if (values.size <= 1) return null
        val mean = meanOrZero(values)
        var sq = 0.0
        for (v in values) {
            val d = v - mean
            sq += d * d
        }
        return sqrt(sq / (values.size - 1))
    }
}
