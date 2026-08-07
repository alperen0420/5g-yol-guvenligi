package expo.modules.trafikyzfinal

import expo.modules.kotlin.records.Field
import expo.modules.kotlin.records.Record

data class HlsRecordingOptions(
  @Field val correlationId: String = "",
  @Field val deadlineSeconds: Double = 300.0,
  @Field val expectedHeight: Int = 0,
  @Field val expectedDurationSeconds: Double = 0.0,
  @Field val expectedWidth: Int = 0,
  @Field val flowId: String = "",
  @Field val hlsUrl: String = "",
  @Field val masterHlsUrl: String = "",
  @Field val outputFileName: String = "video.mp4",
  @Field val quality: String = "240p"
) : Record

data class HlsVariantOptions(
  @Field val hlsUrl: String = "",
  @Field val quality: String = "240p"
) : Record

data class ArchiveOptions(
  @Field val archiveFileName: String = "video.zip",
  @Field val compression: String = "store",
  @Field val flowId: String = "",
  @Field val sourceFileName: String = "video.mp4",
  @Field val sourceFileUri: String = "",
  @Field val sourceSha256: String = ""
) : Record

data class ShareOptions(
  @Field val chooserTitle: String = "Lifebox ile paylaş",
  @Field val fileName: String = "video.zip",
  @Field val fileUri: String = "",
  @Field val mimeType: String = "application/zip"
) : Record

data class UploadOptions(
  @Field val authorization: String = "",
  @Field val correlationId: String = "",
  @Field val durationSeconds: Double = 0.0,
  @Field val endpointUrl: String = "",
  @Field val fileName: String = "video.mp4",
  @Field val fileSizeBytes: Double = 0.0,
  @Field val fileUri: String = "",
  @Field val flowId: String = "",
  @Field val idempotencyKey: String = "",
  @Field val mimeType: String = "video/mp4",
  @Field val networkPolicy: String = "default",
  @Field val requestId: String = "",
  @Field val sha256: String = ""
) : Record

data class HttpRequestOptions(
  @Field val bodyJson: String? = null,
  @Field val endpointUrl: String = "",
  @Field val headers: Map<String, String> = emptyMap(),
  @Field val method: String = "GET",
  @Field val networkPolicy: String = "default"
) : Record

data class CellularNetworkOptions(
  @Field val timeoutMs: Double = 15_000.0
) : Record

class FinalNativeException(
  val nativeCode: String,
  override val message: String,
  cause: Throwable? = null
) : Exception(message, cause)

fun requireHttpUrl(value: String): String {
  val trimmed = value.trim()
  if (!trimmed.startsWith("http://") && !trimmed.startsWith("https://")) {
    throw FinalNativeException("INVALID_URL", "Geçerli bir HTTP(S) adresi gerekli.")
  }
  return trimmed
}

fun safeFileName(value: String, fallback: String): String {
  val candidate = value.substringAfterLast('/').replace(Regex("[^A-Za-z0-9._-]"), "_")
  return candidate.takeIf { it.isNotBlank() && it != "." && it != ".." } ?: fallback
}

fun safeFlowId(value: String): String =
  value.replace(Regex("[^A-Za-z0-9_-]"), "_").take(80).ifBlank { "flow" }
