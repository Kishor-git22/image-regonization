package io.github.kishorgit22.artlens.crashes

import android.app.ActivityManager
import android.app.ApplicationExitInfo
import android.content.Context
import android.os.Build
import com.facebook.react.common.JavascriptException
import expo.modules.kotlin.exception.Exceptions
import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition
import java.io.File
import java.io.InputStream
import org.json.JSONArray
import org.json.JSONObject

/**
 * Crashes in the app's Android code, for the error reports (#404). It sends nothing itself:
 * src/nativeCrashes.ts cleans what this returns, and src/errors.ts sends it like any other error.
 *
 * - Kotlin and Java: an uncaught exception's types, messages and stack frames are saved, nothing else.
 * - C++: nothing runs at the crash. Android 12+ keeps its own crash record, read at the next start.
 *
 * Until `start` is called nothing is watched, saved or read; `clear` ends it and deletes what was saved.
 */
class NativeCrashesModule : Module() {
  private val context: Context
    get() = appContext.reactContext ?: throw Exceptions.ReactContextLost()

  override fun definition() = ModuleDefinition {
    Name("ArtLensNativeCrashes")
    Function("start") { Crashes.start(context) }
    Function("clear") { Crashes.clear(context) }
  }
}

private object Crashes {
  private const val MAX_EXCEPTIONS = 5
  private const val MAX_FRAMES = 30
  private const val MAX_MESSAGE = 2000
  private const val MAX_RECORDS = 5
  private const val MAX_RECORD_BYTES = 8 * 1024 * 1024
  private const val SINCE = "since"
  private const val SAVED = "java-" // java-<time>.json

  @Volatile private var watching: File? = null
  private var installed = false

  // Not in the phone's backup, so a crash never moves to another phone.
  private fun folder(context: Context) = File(context.noBackupFilesDir, "native-crashes")

  /** Watch for crashes, and return those since the last start. Each is returned once, so a bad one can't come back. */
  @Synchronized
  fun start(context: Context): List<Map<String, Any?>> {
    val folder = folder(context)
    check(folder.isDirectory || folder.mkdirs()) { "No folder for crashes" }
    watch(folder) // first: a problem below must not leave this run without it
    val updated = context.packageManager.getPackageInfo(context.packageName, 0).lastUpdateTime
    val sinceFile = File(folder, SINCE)
    // No time: reports were just turned on, or this is the first start. Earlier crashes are not ours to send.
    val since = if (sinceFile.exists()) sinceFile.readText().toLongOrNull() else null
    sinceFile.writeText(System.currentTimeMillis().toString())
    val saved = folder.listFiles { file -> file.name.startsWith(SAVED) }.orEmpty()
    if (since == null) {
      saved.forEach { it.delete() }
      return emptyList()
    }
    // A crash from before an app update would be reported with the wrong version, so it is left out.
    val found = mutableListOf<Map<String, Any?>>()
    for (file in saved) {
      val text = runCatching { file.readText() }.getOrNull() ?: continue // kept, and tried at the next start
      val time = file.name.removePrefix(SAVED).substringBefore('.').toLongOrNull()
      if (file.delete() && time != null && time > updated) found += mapOf("time" to time.toDouble(), "java" to text)
    }
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
      found += runCatching { systemRecords(context, maxOf(since, updated)) }.getOrDefault(emptyList())
    }
    return found
  }

  private fun watch(folder: File) {
    watching = folder
    if (installed) return
    installed = true
    val next = Thread.getDefaultUncaughtExceptionHandler()
    Thread.setDefaultUncaughtExceptionHandler { thread, error ->
      try {
        save(error)
      } catch (_: Throwable) {
        // The app is closing already; a failure in here must not change how.
      }
      next?.uncaughtException(thread, error)
    }
  }

  @Synchronized
  fun clear(context: Context) {
    watching = null
    val folder = folder(context)
    folder.deleteRecursively()
    check(!folder.exists()) { "Saved crashes could not be deleted" }
  }

  @Synchronized
  private fun save(error: Throwable) {
    val folder = watching ?: return
    val chain = generateSequence(error) { it.cause }.take(MAX_EXCEPTIONS).toList()
    if (chain.any { it is JavascriptException }) return // reported by src/errors.ts already
    val exceptions = JSONArray()
    for (item in chain) {
      val frames = JSONArray()
      for (frame in item.stackTrace.take(MAX_FRAMES)) {
        frames.put(
          JSONObject()
            .put("module", frame.className)
            .put("function", frame.methodName)
            .put("filename", frame.fileName)
            .put("lineno", frame.lineNumber),
        )
      }
      exceptions.put(
        JSONObject()
          .put("type", item.javaClass.name)
          .put("value", item.message?.take(MAX_MESSAGE))
          .put("frames", frames),
      )
    }
    File(folder, "$SAVED${System.currentTimeMillis()}.json").writeText(exceptions.toString())
  }

  @androidx.annotation.RequiresApi(Build.VERSION_CODES.S)
  private fun systemRecords(context: Context, after: Long): List<Map<String, Any?>> {
    val manager = context.getSystemService(Context.ACTIVITY_SERVICE) as ActivityManager
    return manager.getHistoricalProcessExitReasons(null, 0, MAX_RECORDS)
      .filter { it.reason == ApplicationExitInfo.REASON_CRASH_NATIVE && it.timestamp > after }
      .mapNotNull { info ->
        // One that can't be read must not hold up the others.
        val record = runCatching { info.traceInputStream?.use(::readLimited) }.getOrNull() ?: return@mapNotNull null
        mapOf("time" to info.timestamp.toDouble(), "record" to record)
      }
  }

  /** The whole stream, or null when it is larger than any real record. */
  private fun readLimited(stream: InputStream): ByteArray? {
    val out = java.io.ByteArrayOutputStream()
    val buffer = ByteArray(64 * 1024)
    while (true) {
      val count = stream.read(buffer)
      if (count < 0) return out.toByteArray()
      out.write(buffer, 0, count)
      if (out.size() > MAX_RECORD_BYTES) return null
    }
  }
}
