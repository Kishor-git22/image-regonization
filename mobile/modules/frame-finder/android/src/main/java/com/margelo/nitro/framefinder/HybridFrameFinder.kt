package com.margelo.nitro.framefinder

import androidx.annotation.Keep
import com.facebook.proguard.annotations.DoNotStrip

/**
 * Android has no Apple Vision. Until the ML Kit finder is added, this finds nothing, and the app
 * uses its own JavaScript finder on Android.
 */
@Keep
@DoNotStrip
class HybridFrameFinder : HybridFrameFinderSpec() {
  override fun findRectangles(bufferPointer: ULong, orientation: String): Array<FoundRectangle> = emptyArray()
}
