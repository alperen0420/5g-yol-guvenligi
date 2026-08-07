package expo.modules.trafikyzfinal

import android.content.Context
import android.app.Application
import android.media.MediaExtractor
import android.media.MediaFormat
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.StatFs
import android.util.Log
import androidx.media3.common.MediaItem
import androidx.media3.common.MimeTypes
import androidx.media3.common.util.UnstableApi
import androidx.media3.transformer.Composition
import androidx.media3.transformer.EditedMediaItem
import androidx.media3.transformer.ExportException
import androidx.media3.transformer.ExportResult
import androidx.media3.transformer.ProgressHolder
import androidx.media3.transformer.Transformer
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.File
import java.net.URI
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CountDownLatch
import java.util.concurrent.ExecutorService
import java.util.concurrent.TimeUnit

private data class HlsVariant(
  val bandwidth: Long,
  val height: Int,
  val url: String,
  val width: Int
)

private data class SelectedHls(
  val bandwidth: Long,
  val height: Int,
  val segmentCount: Int,
  val url: String,
  val width: Int
)

private data class RecordingJob(
  val deadlineSeconds: Double,
  val directory: File,
  val expectedDurationSeconds: Double,
  val id: String,
  val outputFile: File,
  val quality: String,
  val startedAtMs: Long,
  @Volatile var completedWithinDeadline: Boolean = false,
  @Volatile var durationSeconds: Double = 0.0,
  @Volatile var errorCode: String? = null,
  @Volatile var fileSizeBytes: Long = 0,
  @Volatile var message: String? = null,
  @Volatile var outputHeight: Int = 0,
  @Volatile var outputWidth: Int = 0,
  @Volatile var phase: String = "CAPTURING",
  @Volatile var progress: Int = 0,
  @Volatile var availableStorageBytes: Long = 0,
  @Volatile var audioPresent: Boolean = false,
  @Volatile var audioVideoDurationDeltaSeconds: Double = 0.0,
  @Volatile var elapsedSeconds: Double = 0.0,
  @Volatile var observedInBackground: Boolean = false,
  @Volatile var requiredStorageBytes: Long = 0,
  @Volatile var segmentCount: Int = 0,
  @Volatile var selectedBandwidth: Long = 0,
  @Volatile var selectedHeight: Int = 0,
  @Volatile var selectedWidth: Int = 0,
  @Volatile var sha256: String? = null,
  @Volatile var status: String = "CAPTURING",
  @Volatile var transformer: Transformer? = null,
  @Volatile var wakeLock: PowerManager.WakeLock? = null
)

@UnstableApi
class HlsRecordingManager(
  private val context: Context,
  private val ioExecutor: ExecutorService
) {
  private val jobs = ConcurrentHashMap<String, RecordingJob>()
  private val mainHandler = Handler(Looper.getMainLooper())
  private val httpClient = OkHttpClient.Builder()
    .connectTimeout(15, TimeUnit.SECONDS)
    .readTimeout(45, TimeUnit.SECONDS)
    .callTimeout(60, TimeUnit.SECONDS)
    .build()

  init {
    AppVisibilityTracker.install(context.applicationContext as Application)
  }

  fun start(options: HlsRecordingOptions): Map<String, Any?> {
    AppVisibilityTracker.assumeVisible()
    val hlsUrl = requireHttpUrl(options.hlsUrl)
    val masterHlsUrl = requireHttpUrl(options.masterHlsUrl.ifBlank { options.hlsUrl })
    val deadline = options.deadlineSeconds.coerceIn(30.0, 300.0)
    val jobId = "rec_${UUID.randomUUID().toString().replace("-", "").take(20)}"
    val directory = File(context.filesDir, "final_runs/$jobId").apply { mkdirs() }
    val outputFile = File(directory, safeFileName(options.outputFileName, "video.mp4"))
    if (outputFile.exists()) outputFile.delete()

    val job = RecordingJob(
      deadlineSeconds = deadline,
      directory = directory,
      expectedDurationSeconds = options.expectedDurationSeconds,
      id = jobId,
      outputFile = outputFile,
      quality = options.quality,
      startedAtMs = System.currentTimeMillis()
    )
    jobs[jobId] = job
    job.wakeLock = (context.getSystemService(Context.POWER_SERVICE) as PowerManager)
      .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "TrafikYZ:HlsRecording:$jobId")
      .apply { acquire(((deadline + 30.0) * 1000.0).toLong()) }
    try {
      RecordingForegroundService.start(context, jobId)
    } catch (error: Exception) {
      releaseWakeLock(job)
      jobs.remove(jobId)
      throw FinalNativeException(
        "FOREGROUND_SERVICE_FAILED",
        "Kayıt işlemi Android foreground servisi olarak başlatılamadı.",
        error
      )
    }
    persist(job)

    ioExecutor.execute {
      try {
        val selected = selectVariant(masterHlsUrl, options.quality)
        if (selected.url != hlsUrl) {
          throw FinalNativeException(
            "HLS_VARIANT_URL_MISMATCH",
            "Oynatıcı ile kayıt aynı HLS varyantını kullanmıyor."
          )
        }
        if (
          (options.expectedWidth > 0 && selected.width != options.expectedWidth) ||
          (options.expectedHeight > 0 && selected.height != options.expectedHeight)
        ) {
          throw FinalNativeException(
            "HLS_VARIANT_RESOLUTION_MISMATCH",
            "Seçilen HLS varyantı beklenen çözünürlükle eşleşmiyor."
          )
        }
        job.selectedBandwidth = selected.bandwidth
        job.selectedHeight = selected.height
        job.selectedWidth = selected.width
        job.segmentCount = selected.segmentCount
        ensureStorageCapacity(job)
        persist(job)
        mainHandler.post { beginExport(job, selected.url) }
      } catch (error: Exception) {
        val nativeError = error as? FinalNativeException
        fail(
          job,
          nativeError?.nativeCode ?: "HLS_PLAYLIST_FAILED",
          nativeError?.message ?: "HLS yayını okunamadı.",
          error
        )
      }
    }

    return snapshot(job)
  }

  fun resolve(options: HlsVariantOptions): Map<String, Any?> {
    val selected = selectVariant(requireHttpUrl(options.hlsUrl), options.quality)
    return mapOf(
      "bandwidth" to selected.bandwidth.toDouble(),
      "height" to selected.height,
      "quality" to options.quality.trim().lowercase(),
      "segmentCount" to selected.segmentCount,
      "url" to selected.url,
      "width" to selected.width
    )
  }

  fun status(jobId: String): Map<String, Any?> {
    val safeId = safeFlowId(jobId)
    val job = jobs[jobId] ?: restore(safeId)
      ?: throw FinalNativeException("RECORDING_NOT_FOUND", "Kayıt işi bulunamadı.")
    return snapshot(job)
  }

  fun cleanup(jobId: String): Map<String, Any?> {
    if (!Regex("^rec_[a-fA-F0-9]{20}$").matches(jobId)) {
      throw FinalNativeException("INVALID_RECORDING_ID", "Temizlenecek kayıt kimliği geçersiz.")
    }
    val finalRoot = File(context.filesDir, "final_runs").canonicalFile
    val directory = File(finalRoot, jobId).canonicalFile
    if (!directory.path.startsWith(finalRoot.path + File.separator)) {
      throw FinalNativeException("RECORDING_OUTSIDE_APP_STORAGE", "Kayıt klasörü uygulama alanının dışında.")
    }

    val job = jobs.remove(jobId)
    if (job != null) {
      job.status = "FAILED"
      job.phase = "FAILED"
      job.errorCode = "RECORDING_CLEARED"
      job.message = "Akış sıfırlandığı için yerel kayıt temizlendi."
      releaseWakeLock(job)
      RecordingForegroundService.stop(context, job.id)
      val latch = CountDownLatch(1)
      mainHandler.post {
        try {
          job.transformer?.cancel()
        } catch (_: Exception) {
          // The private run directory is still removed below.
        } finally {
          job.transformer = null
          latch.countDown()
        }
      }
      latch.await(5, TimeUnit.SECONDS)
    }

    val existed = directory.exists()
    if (existed && !directory.deleteRecursively()) {
      throw FinalNativeException("RECORDING_CLEANUP_FAILED", "Eski MP4/ZIP dosyaları temizlenemedi.")
    }
    return mapOf("deleted" to existed, "jobId" to jobId)
  }

  private fun beginExport(job: RecordingJob, selectedUrl: String) {
    if (job.status == "FAILED") return

    val mediaItemBuilder = MediaItem.Builder()
      .setUri(Uri.parse(selectedUrl))
      .setMimeType(MimeTypes.APPLICATION_M3U8)
    if (job.expectedDurationSeconds > 0) {
      mediaItemBuilder.setClippingConfiguration(
        MediaItem.ClippingConfiguration.Builder()
          .setEndPositionMs((job.expectedDurationSeconds * 1000.0).toLong())
          .build()
      )
    }
    val mediaItem = mediaItemBuilder.build()
    val editedMediaItem = EditedMediaItem.Builder(mediaItem).build()

    val transformer = Transformer.Builder(context)
      .addListener(object : Transformer.Listener {
        override fun onCompleted(composition: Composition, exportResult: ExportResult) {
          if (job.status == "FAILED") return
          job.phase = "TRANSCODING"
          job.status = "TRANSCODING"
          job.progress = 96
          persist(job)
          finalizeOutput(job)
        }

        override fun onError(
          composition: Composition,
          exportResult: ExportResult,
          exportException: ExportException
        ) {
          if (job.status == "FAILED") return
          fail(job, "HLS_EXPORT_FAILED", "HLS yayını MP4'e dönüştürülemedi.", exportException)
        }
      })
      .build()

    job.transformer = transformer
    job.status = "CAPTURING"
    job.phase = "CAPTURING"
    persist(job)

    try {
      transformer.start(editedMediaItem, job.outputFile.absolutePath)
      monitorProgress(job, transformer)
      val remainingMs = (job.deadlineSeconds * 1000.0 - (System.currentTimeMillis() - job.startedAtMs))
        .toLong()
        .coerceAtLeast(1L)
      mainHandler.postDelayed({ enforceDeadline(job) }, remainingMs)
    } catch (error: Exception) {
      fail(job, "HLS_EXPORT_START_FAILED", "MP4 kaydı başlatılamadı.", error)
    }
  }

  private fun monitorProgress(job: RecordingJob, transformer: Transformer) {
    val holder = ProgressHolder()
    mainHandler.post(object : Runnable {
      override fun run() {
        if (job.status !in setOf("CAPTURING", "TRANSCODING")) return
        try {
          if (!AppVisibilityTracker.isVisible()) job.observedInBackground = true
          val progressState = transformer.getProgress(holder)
          if (progressState != Transformer.PROGRESS_STATE_NOT_STARTED) {
            val previousProgress = job.progress
            job.progress = maxOf(job.progress, holder.progress.coerceIn(0, 95))
            job.phase = if (job.progress >= 92) "TRANSCODING" else "CAPTURING"
            job.status = job.phase
            if (job.progress != previousProgress) {
              RecordingForegroundService.update(context, job.id, job.progress)
            }
          }
        } catch (_: Exception) {
          // The terminal listener owns the final status.
        }
        mainHandler.postDelayed(this, 500)
      }
    })
  }

  private fun enforceDeadline(job: RecordingJob) {
    if (job.status !in setOf("CAPTURING", "TRANSCODING")) return
    try {
      job.transformer?.cancel()
    } catch (_: Exception) {
      // The deadline result remains authoritative.
    }
    job.outputFile.delete()
    fail(job, "RECORDING_DEADLINE_EXCEEDED", "Mobil kayıt 5 dakikalık sınırı aştı.", null)
  }

  private fun finalizeOutput(job: RecordingJob) {
    ioExecutor.execute {
      try {
        if (!job.outputFile.isFile || job.outputFile.length() <= 0) {
          throw FinalNativeException("EMPTY_MP4", "MP4 çıktısı oluşturulamadı.")
        }
        val elapsedMs = System.currentTimeMillis() - job.startedAtMs
        job.elapsedSeconds = elapsedMs / 1000.0
        val completedWithinDeadline = elapsedMs <= (job.deadlineSeconds * 1000.0).toLong()
        if (!completedWithinDeadline) {
          job.outputFile.delete()
          throw FinalNativeException("RECORDING_DEADLINE_EXCEEDED", "Mobil kayıt 5 dakikalık sınırı aştı.")
        }

        job.fileSizeBytes = job.outputFile.length()
        job.sha256 = sha256(job.outputFile)
        job.durationSeconds = mediaDurationSeconds(job.outputFile)
          .takeIf { it > 0 }
          ?: job.expectedDurationSeconds
        val outputDimensions = mediaDimensions(job.outputFile)
        job.outputWidth = outputDimensions.first
        job.outputHeight = outputDimensions.second
        if (job.outputHeight != job.selectedHeight || job.outputWidth != job.selectedWidth) {
          job.outputFile.delete()
          throw FinalNativeException(
            "MP4_RESOLUTION_MISMATCH",
            "MP4 çözünürlüğü seçilen ${job.selectedWidth}x${job.selectedHeight} HLS varyantıyla eşleşmiyor."
          )
        }
        if (job.expectedDurationSeconds > 0 && job.durationSeconds < job.expectedDurationSeconds * 0.95) {
          job.outputFile.delete()
          throw FinalNativeException("INCOMPLETE_MP4", "MP4 süresi istenen QoD kayıt aralığını içermiyor.")
        }
        if (job.expectedDurationSeconds > 0 && job.durationSeconds > job.expectedDurationSeconds + 1.5) {
          job.outputFile.delete()
          throw FinalNativeException("MP4_DURATION_MISMATCH", "MP4 süresi QoD süresini aşıyor.")
        }
        val trackDurations = mediaTrackDurations(job.outputFile)
        job.audioPresent = trackDurations.audioDurationSeconds > 0
        job.audioVideoDurationDeltaSeconds = if (job.audioPresent && trackDurations.videoDurationSeconds > 0) {
          kotlin.math.abs(trackDurations.audioDurationSeconds - trackDurations.videoDurationSeconds)
        } else {
          0.0
        }
        if (!job.audioPresent) {
          job.outputFile.delete()
          throw FinalNativeException("MP4_AUDIO_MISSING", "MP4 çıktısında ses izi bulunamadı.")
        }
        if (job.audioVideoDurationDeltaSeconds > 0.5) {
          job.outputFile.delete()
          throw FinalNativeException("MP4_AV_SYNC_MISMATCH", "MP4 ses ve video süreleri senkron değil.")
        }
        job.completedWithinDeadline = true
        job.phase = "READY"
        job.status = "READY"
        job.progress = 100
        job.transformer = null
        releaseWakeLock(job)
        RecordingForegroundService.stop(context, job.id)
        persist(job)
        Log.i("TrafikYzQualification", JSONObject(snapshot(job)).toString())
      } catch (error: Exception) {
        val nativeCode = (error as? FinalNativeException)?.nativeCode ?: "MP4_FINALIZE_FAILED"
        fail(job, nativeCode, error.message ?: "MP4 çıktısı doğrulanamadı.", error)
      }
    }
  }

  private fun selectVariant(masterUrl: String, quality: String): SelectedHls {
    val master = fetchText(masterUrl)
    val lines = master.lineSequence().map(String::trim).filter(String::isNotBlank).toList()
    val variants = mutableListOf<HlsVariant>()

    lines.forEachIndexed { index, line ->
      if (!line.startsWith("#EXT-X-STREAM-INF", ignoreCase = true)) return@forEachIndexed
      val uriLine = lines.getOrNull(index + 1)?.takeUnless { it.startsWith("#") } ?: return@forEachIndexed
      val resolution = Regex("RESOLUTION=(\\d+)x(\\d+)", RegexOption.IGNORE_CASE).find(line)
      val width = resolution?.groupValues?.getOrNull(1)?.toIntOrNull() ?: 0
      val height = resolution?.groupValues?.getOrNull(2)?.toIntOrNull() ?: 0
      val bandwidth = Regex("(?:AVERAGE-)?BANDWIDTH=(\\d+)", RegexOption.IGNORE_CASE)
        .find(line)?.groupValues?.getOrNull(1)?.toLongOrNull() ?: 0L
      if (width > 0 && height > 0 && bandwidth > 0) {
        variants += HlsVariant(
          bandwidth = bandwidth,
          height = height,
          url = URI(masterUrl).resolve(uriLine).toString(),
          width = width
        )
      }
    }

    if (variants.isEmpty()) {
      throw FinalNativeException(
        "HLS_MASTER_REQUIRED",
        "HLS kaynağı çözünürlük bilgili bir master oynatma listesi döndürmedi."
      )
    }

    val targetResolution = when (quality.trim().lowercase()) {
      "240p" -> 426 to 240
      "1080p" -> 1920 to 1080
      else -> throw FinalNativeException(
        "HLS_QUALITY_UNSUPPORTED",
        "Yalnız 240p veya 1080p HLS kalitesi seçilebilir."
      )
    }
    val targetWidth = targetResolution.first
    val targetHeight = targetResolution.second
    val candidates = variants.filter { variant ->
      variant.width == targetWidth && variant.height == targetHeight
    }
    val selected = when {
      candidates.isEmpty() -> throw FinalNativeException(
        "HLS_TARGET_VARIANT_MISSING",
        "HLS master listesinde ${targetWidth}x${targetHeight} varyant bulunamadı."
      )
      targetHeight == 240 -> candidates.minBy { variant -> variant.bandwidth }
      else -> candidates.maxBy { variant -> variant.bandwidth }
    }

    val mediaPlaylist = fetchText(selected.url)
    val segmentCount = mediaPlaylist.lineSequence().count { it.trim().startsWith("#EXTINF", ignoreCase = true) }
    if (segmentCount <= 0) {
      throw FinalNativeException("HLS_SEGMENTS_MISSING", "Seçilen HLS varyantında video segmenti bulunamadı.")
    }
    return SelectedHls(
      bandwidth = selected.bandwidth,
      height = selected.height,
      segmentCount = segmentCount,
      url = selected.url,
      width = selected.width
    )
  }

  private fun ensureStorageCapacity(job: RecordingJob) {
    val estimatedMediaBytes = if (job.expectedDurationSeconds > 0 && job.selectedBandwidth > 0) {
      ((job.selectedBandwidth.toDouble() / 8.0) * job.expectedDurationSeconds).toLong()
    } else {
      0L
    }
    val minimumWorkingSpace = 256L * 1024L * 1024L
    val required = maxOf(minimumWorkingSpace, estimatedMediaBytes * 2L + 64L * 1024L * 1024L)
    val available = StatFs(job.directory.absolutePath).availableBytes
    job.requiredStorageBytes = required
    job.availableStorageBytes = available
    if (available < required) {
      throw FinalNativeException(
        "INSUFFICIENT_STORAGE",
        "MP4 ve geçici dosyalar için cihazda yeterli boş alan yok."
      )
    }
  }

  private fun fetchText(url: String): String {
    val request = Request.Builder().url(requireHttpUrl(url)).header("Accept", "application/vnd.apple.mpegurl, application/x-mpegURL, text/plain").build()
    httpClient.newCall(request).execute().use { response ->
      if (!response.isSuccessful) throw FinalNativeException("HLS_HTTP_${response.code}", "HLS yayını okunamadı.")
      return response.body?.string()?.takeIf { it.contains("#EXTM3U") }
        ?: throw FinalNativeException("INVALID_HLS", "Geçerli HLS oynatma listesi alınamadı.")
    }
  }

  private fun sha256(file: File): String {
    val digest = MessageDigest.getInstance("SHA-256")
    file.inputStream().buffered().use { input ->
      val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
      while (true) {
        val count = input.read(buffer)
        if (count < 0) break
        digest.update(buffer, 0, count)
      }
    }
    return digest.digest().joinToString("") { "%02x".format(it) }
  }

  private fun mediaDurationSeconds(file: File): Double {
    val retriever = MediaMetadataRetriever()
    return try {
      retriever.setDataSource(file.absolutePath)
      (retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toDoubleOrNull() ?: 0.0) / 1000.0
    } finally {
      retriever.release()
    }
  }

  private fun mediaDimensions(file: File): Pair<Int, Int> {
    val retriever = MediaMetadataRetriever()
    return try {
      retriever.setDataSource(file.absolutePath)
      val width = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_WIDTH)?.toIntOrNull() ?: 0
      val height = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_HEIGHT)?.toIntOrNull() ?: 0
      width to height
    } finally {
      retriever.release()
    }
  }

  private data class TrackDurations(
    val audioDurationSeconds: Double,
    val videoDurationSeconds: Double
  )

  private fun mediaTrackDurations(file: File): TrackDurations {
    val extractor = MediaExtractor()
    return try {
      extractor.setDataSource(file.absolutePath)
      var audioDurationUs = 0L
      var videoDurationUs = 0L
      for (index in 0 until extractor.trackCount) {
        val format = extractor.getTrackFormat(index)
        val mime = format.getString(MediaFormat.KEY_MIME).orEmpty()
        val durationUs = if (format.containsKey(MediaFormat.KEY_DURATION)) {
          format.getLong(MediaFormat.KEY_DURATION)
        } else {
          0L
        }
        if (mime.startsWith("audio/")) audioDurationUs = maxOf(audioDurationUs, durationUs)
        if (mime.startsWith("video/")) videoDurationUs = maxOf(videoDurationUs, durationUs)
      }
      TrackDurations(
        audioDurationSeconds = audioDurationUs / 1_000_000.0,
        videoDurationSeconds = videoDurationUs / 1_000_000.0
      )
    } finally {
      extractor.release()
    }
  }

  private fun fail(job: RecordingJob, code: String, message: String, cause: Throwable?) {
    job.errorCode = code
    job.message = message
    job.phase = "FAILED"
    job.status = "FAILED"
    job.transformer = null
    releaseWakeLock(job)
    RecordingForegroundService.stop(context, job.id)
    persist(job)
    Log.i("TrafikYzQualification", JSONObject(snapshot(job)).toString())
    cause?.let { /* Intentionally do not surface URLs, tokens, or local paths. */ }
  }

  private fun snapshot(job: RecordingJob): Map<String, Any?> = buildMap {
    put("jobId", job.id)
    put("status", job.status)
    put("phase", job.phase)
    put("progress", job.progress)
    put("quality", job.quality)
    put("outputHeight", job.outputHeight)
    put("outputWidth", job.outputWidth)
    put("selectedBandwidth", job.selectedBandwidth.toDouble())
    put("selectedHeight", job.selectedHeight)
    put("selectedWidth", job.selectedWidth)
    put("segmentCount", job.segmentCount)
    put("availableStorageBytes", job.availableStorageBytes.toDouble())
    put("audioPresent", job.audioPresent)
    put("audioVideoDurationDeltaSeconds", job.audioVideoDurationDeltaSeconds)
    put("elapsedSeconds", job.elapsedSeconds)
    put("observedInBackground", job.observedInBackground)
    put("requiredStorageBytes", job.requiredStorageBytes.toDouble())
    job.message?.let { put("message", it) }
    job.errorCode?.let { put("code", it) }
    if (job.status == "READY") {
      put("fileName", job.outputFile.name)
      put("fileUri", job.outputFile.toURI().toString())
      put("fileSizeBytes", job.fileSizeBytes.toDouble())
      put("sha256", job.sha256)
      put("durationSeconds", job.durationSeconds)
      put("completedWithinDeadline", job.completedWithinDeadline)
    }
  }

  private fun persist(job: RecordingJob) {
    try {
      val payload = JSONObject(snapshot(job)).apply {
        put("deadlineSeconds", job.deadlineSeconds)
        put("expectedDurationSeconds", job.expectedDurationSeconds)
        put("startedAtMs", job.startedAtMs)
      }
      File(job.directory, "recording.json").writeText(payload.toString())
    } catch (_: Exception) {
      // Persistence supports resume diagnostics but must not interrupt recording.
    }
  }

  private fun releaseWakeLock(job: RecordingJob) {
    val wakeLock = job.wakeLock
    if (wakeLock?.isHeld == true) wakeLock.release()
    job.wakeLock = null
  }

  private fun restore(jobId: String): RecordingJob? {
    val directory = File(context.filesDir, "final_runs/$jobId")
    val metadata = File(directory, "recording.json")
    if (!metadata.isFile) return null
    return try {
      val payload = JSONObject(metadata.readText())
      val fileName = safeFileName(payload.optString("fileName", "video.mp4"), "video.mp4")
      val restored = RecordingJob(
        deadlineSeconds = payload.optDouble("deadlineSeconds", 300.0),
        directory = directory,
        expectedDurationSeconds = payload.optDouble("expectedDurationSeconds", 0.0),
        id = jobId,
        outputFile = File(directory, fileName),
        quality = payload.optString("quality", "240p"),
        startedAtMs = payload.optLong("startedAtMs", System.currentTimeMillis()),
        completedWithinDeadline = payload.optBoolean("completedWithinDeadline", false),
        audioPresent = payload.optBoolean("audioPresent", false),
        audioVideoDurationDeltaSeconds = payload.optDouble("audioVideoDurationDeltaSeconds", 0.0),
        durationSeconds = payload.optDouble("durationSeconds", 0.0),
        elapsedSeconds = payload.optDouble("elapsedSeconds", 0.0),
        errorCode = payload.optString("code").takeIf(String::isNotBlank),
        fileSizeBytes = payload.optDouble("fileSizeBytes", 0.0).toLong(),
        message = payload.optString("message").takeIf(String::isNotBlank),
        outputHeight = payload.optInt("outputHeight", 0),
        outputWidth = payload.optInt("outputWidth", 0),
        observedInBackground = payload.optBoolean("observedInBackground", false),
        phase = payload.optString("phase", "FAILED"),
        progress = payload.optInt("progress", 0),
        availableStorageBytes = payload.optDouble("availableStorageBytes", 0.0).toLong(),
        requiredStorageBytes = payload.optDouble("requiredStorageBytes", 0.0).toLong(),
        segmentCount = payload.optInt("segmentCount", 0),
        selectedBandwidth = payload.optDouble("selectedBandwidth", 0.0).toLong(),
        selectedHeight = payload.optInt("selectedHeight", 0),
        selectedWidth = payload.optInt("selectedWidth", 0),
        sha256 = payload.optString("sha256").takeIf(String::isNotBlank),
        status = payload.optString("status", "FAILED")
      )
      if (restored.status in setOf("CAPTURING", "TRANSCODING")) {
        restored.status = "FAILED"
        restored.phase = "FAILED"
        restored.errorCode = "RECORDING_INTERRUPTED"
        restored.message = "Uygulama kapanınca aktif kayıt kesildi; kayıt yeniden başlatılmalı."
        persist(restored)
      }
      jobs[jobId] = restored
      restored
    } catch (_: Exception) {
      null
    }
  }

  fun shutdown() {
    jobs.values.filter { it.status in setOf("CAPTURING", "TRANSCODING") }.forEach { job ->
      job.status = "FAILED"
      job.phase = "FAILED"
      job.errorCode = "RECORDING_INTERRUPTED"
      job.message = "Uygulama kapandığı için aktif kayıt kesildi."
      releaseWakeLock(job)
      RecordingForegroundService.stop(context, job.id)
      persist(job)
      mainHandler.post {
        try {
          job.transformer?.cancel()
        } catch (_: Exception) {
          // The persisted interrupted status remains authoritative.
        }
      }
    }
  }
}
