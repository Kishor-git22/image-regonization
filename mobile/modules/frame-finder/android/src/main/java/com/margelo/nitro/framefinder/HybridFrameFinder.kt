package com.margelo.nitro.framefinder

import android.util.Log
import androidx.annotation.Keep
import com.facebook.proguard.annotations.DoNotStrip
import com.margelo.nitro.core.ArrayBuffer
import org.opencv.android.OpenCVLoader
import org.opencv.core.CvType
import org.opencv.core.Mat
import org.opencv.core.MatOfPoint
import org.opencv.core.MatOfPoint2f
import org.opencv.core.Size
import org.opencv.imgproc.Imgproc

/**
 * Finds four-sided shapes (a framed painting, a picture on a screen) in the camera's brightness plane with
 * OpenCV, on the phone. Frames are only read, never stored or sent; OpenCV sends nothing anywhere.
 */
@Keep
@DoNotStrip
class HybridFrameFinder : HybridFrameFinderSpec() {
  /** iOS only (Apple Vision); Android uses `findRectanglesInLuma`. */
  override fun findRectangles(bufferPointer: ULong, orientation: String): Array<FoundRectangle> = emptyArray()

  override fun findRectanglesInLuma(luma: ArrayBuffer, width: Double, height: Double, bytesPerRow: Double): Array<FoundRectangle> {
    if (!openCvReady) return emptyArray()
    val w = width.toInt()
    val h = height.toInt()
    val stride = bytesPerRow.toInt()
    if (w < MIN_SIDE_PX || h < MIN_SIDE_PX || stride < w) return emptyArray()
    val bytes = luma.getBuffer(true)
    if (bytes.capacity() < stride * (h - 1) + w) return emptyArray()

    val full = Mat(h, w, CvType.CV_8UC1)
    val small = Mat()
    val edges = Mat()
    val hierarchy = Mat()
    val contours = ArrayList<MatOfPoint>()
    try {
      val row = ByteArray(w)
      for (y in 0 until h) {
        bytes.position(y * stride)
        bytes.get(row, 0, w)
        full.put(y, 0, row)
      }
      // Work on a small copy: enough for a painting's edges, cheap on the camera thread.
      val scale = WORK_WIDTH / w.toDouble()
      Imgproc.resize(full, small, Size(WORK_WIDTH, h * scale), 0.0, 0.0, Imgproc.INTER_AREA)
      Imgproc.GaussianBlur(small, small, Size(5.0, 5.0), 0.0)
      Imgproc.Canny(small, edges, CANNY_LOW, CANNY_HIGH)
      // Close small gaps in a frame's edge so it reads as one shape.
      Imgproc.dilate(edges, edges, closeKernel)
      // Outer outlines only: a thick edge would otherwise give an inner copy of every shape.
      Imgproc.findContours(edges, contours, hierarchy, Imgproc.RETR_EXTERNAL, Imgproc.CHAIN_APPROX_SIMPLE)
      return quadrilaterals(contours, small.cols().toDouble(), small.rows().toDouble())
    } catch (error: Exception) {
      // A frame OpenCV cannot read gives no shapes; the app then uses its own finder for this frame.
      Log.w(TAG, "OpenCV could not read a frame", error)
      return emptyArray()
    } finally {
      contours.forEach { it.release() }
      full.release()
      small.release()
      edges.release()
      hierarchy.release()
    }
  }

  /** Convex four-cornered shapes, at least MIN_SHARE of the frame on each side, largest first, as boxes. */
  private fun quadrilaterals(contours: List<MatOfPoint>, cols: Double, rows: Double): Array<FoundRectangle> {
    val found = ArrayList<FoundRectangle>()
    for (contour in contours) {
      // Cheap size check first: most outlines are small specks, not worth simplifying.
      val outline = Imgproc.boundingRect(contour)
      if (outline.width < cols * MIN_SHARE || outline.height < rows * MIN_SHARE) continue
      val curve = MatOfPoint2f(*contour.toArray())
      val approx = MatOfPoint2f()
      var corners: MatOfPoint? = null
      try {
        val perimeter = Imgproc.arcLength(curve, true)
        Imgproc.approxPolyDP(curve, approx, perimeter * CORNER_TOLERANCE, true)
        if (approx.rows() != 4) continue
        val quad = MatOfPoint(*approx.toArray())
        corners = quad
        val convex = Imgproc.isContourConvex(quad)
        val box = Imgproc.boundingRect(quad)
        if (!convex || box.width < cols * MIN_SHARE || box.height < rows * MIN_SHARE) continue
        val fill = Imgproc.contourArea(approx) / (box.width.toDouble() * box.height)
        found.add(
          FoundRectangle(
            x = box.x / cols,
            y = box.y / rows,
            width = box.width / cols,
            height = box.height / rows,
            // How rectangular it is: a tilted or ragged shape fills less of its box.
            confidence = fill.coerceIn(0.0, 1.0),
          ),
        )
      } finally {
        curve.release()
        approx.release()
        corners?.release()
      }
    }
    return found.sortedByDescending { it.width * it.height }.take(MAX_SHAPES).toTypedArray()
  }

  private companion object {
    /** Loads OpenCV's native library once; false if it cannot be loaded (then nothing is found). */
    const val TAG = "ArtLensFrameFinder"
    val openCvReady: Boolean by lazy {
      val ready = runCatching { OpenCVLoader.initLocal() }.getOrDefault(false)
      // Without OpenCV the app still works, with its own finder; say so once, so it is not a silent downgrade.
      if (!ready) Log.w(TAG, "OpenCV could not be loaded; using the JavaScript finder")
      ready
    }
    /** Closes small gaps in an edge; made once, reused for every frame. */
    val closeKernel: Mat by lazy { Imgproc.getStructuringElement(Imgproc.MORPH_RECT, Size(3.0, 3.0)) }
    const val WORK_WIDTH = 320.0
    const val MIN_SIDE_PX = 16
    const val CANNY_LOW = 50.0
    const val CANNY_HIGH = 150.0
    /** Corners may sit this share of the outline away from a straight line (a painting seen at an angle). */
    const val CORNER_TOLERANCE = 0.02
    /** Shapes narrower or shorter than this share of the frame are ignored (as on iOS). */
    const val MIN_SHARE = 0.12
    const val MAX_SHAPES = 8
  }
}
