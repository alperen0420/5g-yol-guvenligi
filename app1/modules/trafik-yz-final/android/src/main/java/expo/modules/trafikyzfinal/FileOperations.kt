package expo.modules.trafikyzfinal

import android.app.Activity
import android.content.ClipData
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.core.content.FileProvider
import java.io.File
import java.io.InputStream
import java.security.MessageDigest
import java.util.zip.CRC32
import java.util.zip.Deflater
import java.util.zip.ZipEntry
import java.util.zip.ZipFile
import java.util.zip.ZipOutputStream

class FileOperations(private val context: Context) {
  fun prepareArchive(options: ArchiveOptions): Map<String, Any?> {
    val source = requirePrivateFile(options.sourceFileUri)
    if (!source.isFile || source.length() <= 0) {
      throw FinalNativeException("SOURCE_MP4_MISSING", "video.mp4 dosyası bulunamadı.")
    }
    if (!Regex("^[a-fA-F0-9]{64}$").matches(options.sourceSha256)) {
      throw FinalNativeException("INVALID_SOURCE_SHA256", "MP4 SHA-256 değeri geçersiz.")
    }
    val verifiedSourceSha256 = sha256(source)
    if (!verifiedSourceSha256.equals(options.sourceSha256, ignoreCase = true)) {
      throw FinalNativeException("SOURCE_SHA256_MISMATCH", "video.mp4 bütünlük değeri kayıt sonucuyla eşleşmiyor.")
    }

    val archive = File(source.parentFile, safeFileName(options.archiveFileName, "video.zip"))
    if (archive.exists() && !archive.delete()) {
      throw FinalNativeException("ARCHIVE_REPLACE_FAILED", "Eski ZIP dosyası yenilenemedi.")
    }

    val sourceEntryName = safeFileName(options.sourceFileName, "video.mp4")
    val crc = crc32(source)
    ZipOutputStream(archive.outputStream().buffered()).use { zip ->
      zip.setLevel(Deflater.NO_COMPRESSION)
      val entry = ZipEntry(sourceEntryName).apply {
        method = ZipEntry.STORED
        size = source.length()
        compressedSize = source.length()
        this.crc = crc
      }
      zip.putNextEntry(entry)
      source.inputStream().buffered().use { input -> input.copyTo(zip) }
      zip.closeEntry()
    }

    if (!archive.isFile || archive.length() <= source.length()) {
      throw FinalNativeException("ARCHIVE_FAILED", "video.zip oluşturulamadı.")
    }
    val archivedSourceSha256 = verifyStoredArchive(archive, sourceEntryName)
    if (!archivedSourceSha256.equals(verifiedSourceSha256, ignoreCase = true)) {
      archive.delete()
      throw FinalNativeException("ARCHIVE_SHA256_MISMATCH", "ZIP içindeki video.mp4 bütünlük kontrolünden geçmedi.")
    }

    return mapOf(
      "archiveSha256" to sha256(archive),
      "fileName" to archive.name,
      "fileUri" to archive.toURI().toString(),
      "fileSizeBytes" to archive.length().toDouble(),
      "sha256" to verifiedSourceSha256,
      "compression" to "store",
      "verified" to true
    )
  }

  fun shareArchive(activity: Activity, options: ShareOptions): Map<String, Any?> {
    val file = requirePrivateFile(options.fileUri)
    if (!file.isFile) throw FinalNativeException("ARCHIVE_MISSING", "Paylaşılacak ZIP dosyası bulunamadı.")

    val contentUri = FileProvider.getUriForFile(
      context,
      "${context.packageName}.trafikyz.files",
      file
    )
    val sendIntent = Intent(Intent.ACTION_SEND).apply {
      type = options.mimeType.ifBlank { "application/zip" }
      putExtra(Intent.EXTRA_STREAM, contentUri)
      putExtra(Intent.EXTRA_TITLE, options.fileName)
      clipData = ClipData.newUri(context.contentResolver, options.fileName, contentUri)
      addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    }

    val lifebox = context.packageManager.queryIntentActivities(sendIntent, 0).firstOrNull { info ->
      val packageName = info.activityInfo?.packageName.orEmpty()
      val label = info.loadLabel(context.packageManager)?.toString().orEmpty()
      packageName.contains("lifebox", ignoreCase = true) || label.contains("lifebox", ignoreCase = true)
    }

    val targetIntent = if (lifebox != null) {
      Intent(sendIntent).setPackage(lifebox.activityInfo.packageName)
    } else {
      Intent.createChooser(sendIntent, options.chooserTitle)
    }
    activity.startActivity(targetIntent)

    return mapOf(
      "shared" to true,
      "target" to (lifebox?.loadLabel(context.packageManager)?.toString() ?: "chooser"),
      "fileName" to file.name
    )
  }

  fun requirePrivateFile(uriValue: String): File {
    val uri = Uri.parse(uriValue)
    val path = when (uri.scheme?.lowercase()) {
      null, "" -> uriValue
      "file" -> uri.path
      else -> null
    } ?: throw FinalNativeException("UNSUPPORTED_FILE_URI", "Yalnız uygulamanın yerel dosyaları kullanılabilir.")

    val candidate = File(path).canonicalFile
    val finalRoot = File(context.filesDir, "final_runs").canonicalFile
    val insideRoot = candidate.path == finalRoot.path || candidate.path.startsWith(finalRoot.path + File.separator)
    if (!insideRoot) {
      throw FinalNativeException("FILE_OUTSIDE_APP_STORAGE", "Dosya uygulama depolama alanının dışında.")
    }
    return candidate
  }

  private fun crc32(file: File): Long {
    val crc = CRC32()
    file.inputStream().buffered().use { input ->
      val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
      while (true) {
        val count = input.read(buffer)
        if (count < 0) break
        crc.update(buffer, 0, count)
      }
    }
    return crc.value
  }

  private fun sha256(file: File): String = file.inputStream().buffered().use { input -> sha256(input) }

  private fun sha256(input: InputStream): String {
    val digest = MessageDigest.getInstance("SHA-256")
    val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
    while (true) {
      val count = input.read(buffer)
      if (count < 0) break
      digest.update(buffer, 0, count)
    }
    return digest.digest().joinToString("") { "%02x".format(it) }
  }

  private fun verifyStoredArchive(archive: File, expectedEntryName: String): String {
    ZipFile(archive).use { zip ->
      val entries = zip.entries().asSequence().toList()
      if (entries.size != 1 || entries.single().name != expectedEntryName) {
        throw FinalNativeException("ARCHIVE_CONTENT_INVALID", "ZIP yalnız doğrulanmış video.mp4 dosyasını içermeli.")
      }
      val entry = entries.single()
      if (entry.method != ZipEntry.STORED) {
        throw FinalNativeException("ARCHIVE_COMPRESSION_INVALID", "video.mp4 ZIP içinde sıkıştırılmadan saklanmalı.")
      }
      return zip.getInputStream(entry).buffered().use { input -> sha256(input) }
    }
  }
}
