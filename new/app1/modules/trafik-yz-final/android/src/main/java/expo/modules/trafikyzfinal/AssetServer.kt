package expo.modules.trafikyzfinal

import android.content.Context
import fi.iki.elonen.NanoHTTPD
import java.io.ByteArrayInputStream
import java.io.File
import java.io.FilterInputStream
import java.io.InputStream
import java.net.URLDecoder
import java.nio.charset.StandardCharsets

private const val PACKAGED_WEB_ROOT = "trafik_yz_web"

class AssetServer(private val context: Context) {
  private val lock = Any()
  private var server: LocalWebServer? = null

  fun ensureStarted(): String = synchronized(lock) {
    val running = server
    if (running?.isAlive == true) return@synchronized running.homeUrl

    val webRoot = installPackagedAssets()
    val next = LocalWebServer(webRoot)
    next.start(NanoHTTPD.SOCKET_READ_TIMEOUT, false)
    server = next
    next.homeUrl
  }

  private fun installPackagedAssets(): File {
    val target = File(context.filesDir, PACKAGED_WEB_ROOT)
    val marker = File(target, ".installed-version")
    val packageInfo = context.packageManager.getPackageInfo(context.packageName, 0)
    val version = "${packageInfo.versionName}:${packageInfo.lastUpdateTime}"

    if (target.isDirectory && marker.readTextOrNull() == version) return target

    if (target.exists() && !target.deleteRecursively()) {
      throw FinalNativeException("ASSET_INSTALL_FAILED", "Uygulama içeriği güncellenemedi.")
    }
    target.mkdirs()
    copyAssetTree(PACKAGED_WEB_ROOT, target)
    marker.writeText(version)
    return target
  }

  private fun copyAssetTree(assetPath: String, destination: File) {
    val children = context.assets.list(assetPath).orEmpty()
    if (children.isEmpty()) {
      destination.parentFile?.mkdirs()
      context.assets.open(assetPath).use { source ->
        destination.outputStream().buffered().use { target -> source.copyTo(target) }
      }
      return
    }

    destination.mkdirs()
    children.forEach { child ->
      copyAssetTree("$assetPath/$child", File(destination, child))
    }
  }
}

private fun File.readTextOrNull(): String? = try {
  if (isFile) readText() else null
} catch (_: Exception) {
  null
}

private class LocalWebServer(private val root: File) : NanoHTTPD("127.0.0.1", 0) {
  val homeUrl: String
    get() = "http://127.0.0.1:$listeningPort/home.html"

  override fun serve(session: IHTTPSession): Response {
    val decodedPath = try {
      URLDecoder.decode(session.uri.substringBefore('?'), StandardCharsets.UTF_8.name())
    } catch (_: Exception) {
      return textResponse(Response.Status.BAD_REQUEST, "Geçersiz istek.")
    }
    val relativePath = decodedPath.removePrefix("/").ifBlank { "home.html" }
    val requested = File(root, relativePath)
    val canonicalRoot = root.canonicalFile
    val canonicalRequested = try {
      requested.canonicalFile
    } catch (_: Exception) {
      return textResponse(Response.Status.NOT_FOUND, "Dosya bulunamadı.")
    }

    val insideRoot = canonicalRequested.path == canonicalRoot.path
      || canonicalRequested.path.startsWith(canonicalRoot.path + File.separator)
    if (!insideRoot) {
      return textResponse(Response.Status.FORBIDDEN, "Erişim reddedildi.")
    }

    val file = canonicalRequested
    if (!file.isFile) return textResponse(Response.Status.NOT_FOUND, "Dosya bulunamadı.")
    return fileResponse(session, file)
  }

  private fun fileResponse(session: IHTTPSession, file: File): Response {
    val totalLength = file.length()
    val mime = mimeType(file.name)
    val range = parseRange(session.headers["range"], totalLength)
    val isHead = session.method == Method.HEAD

    if (range == null) {
      val stream = if (isHead) ByteArrayInputStream(byteArrayOf()) else file.inputStream().buffered()
      return newFixedLengthResponse(Response.Status.OK, mime, stream, if (isHead) 0 else totalLength).apply {
        addHeader("Accept-Ranges", "bytes")
        addHeader("Cache-Control", if (file.extension == "html") "no-cache" else "public, max-age=31536000")
        if (isHead) addHeader("Content-Length", totalLength.toString())
      }
    }

    val (start, end) = range
    val length = end - start + 1
    val input = if (isHead) {
      ByteArrayInputStream(byteArrayOf())
    } else {
      file.inputStream().buffered().also { it.skipFully(start) }.let { BoundedInputStream(it, length) }
    }
    return newFixedLengthResponse(Response.Status.PARTIAL_CONTENT, mime, input, if (isHead) 0 else length).apply {
      addHeader("Accept-Ranges", "bytes")
      addHeader("Content-Range", "bytes $start-$end/$totalLength")
      addHeader("Cache-Control", "public, max-age=31536000")
      if (isHead) addHeader("Content-Length", length.toString())
    }
  }

  private fun parseRange(header: String?, totalLength: Long): Pair<Long, Long>? {
    if (header.isNullOrBlank() || !header.startsWith("bytes=")) return null
    val first = header.removePrefix("bytes=").substringBefore(',').trim()
    val parts = first.split('-', limit = 2)
    val start = parts.getOrNull(0)?.toLongOrNull() ?: return null
    val requestedEnd = parts.getOrNull(1)?.toLongOrNull() ?: (totalLength - 1)
    if (start < 0 || start >= totalLength) return null
    return start to requestedEnd.coerceAtMost(totalLength - 1).coerceAtLeast(start)
  }

  private fun mimeType(name: String): String = when (name.substringAfterLast('.', "").lowercase()) {
    "css" -> "text/css; charset=utf-8"
    "html" -> "text/html; charset=utf-8"
    "js", "mjs" -> "text/javascript; charset=utf-8"
    "json" -> "application/json; charset=utf-8"
    "mp4" -> "video/mp4"
    "png" -> "image/png"
    "svg" -> "image/svg+xml"
    "woff2" -> "font/woff2"
    "zip" -> "application/zip"
    else -> "application/octet-stream"
  }

  private fun textResponse(status: Response.Status, text: String): Response =
    newFixedLengthResponse(status, "text/plain; charset=utf-8", text)
}

private fun InputStream.skipFully(byteCount: Long) {
  var remaining = byteCount
  while (remaining > 0) {
    val skipped = skip(remaining)
    if (skipped > 0) {
      remaining -= skipped
    } else if (read() == -1) {
      break
    } else {
      remaining -= 1
    }
  }
}

private class BoundedInputStream(input: InputStream, private var remaining: Long) : FilterInputStream(input) {
  override fun read(): Int {
    if (remaining <= 0) return -1
    val value = super.read()
    if (value != -1) remaining -= 1
    return value
  }

  override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
    if (remaining <= 0) return -1
    val allowed = minOf(length.toLong(), remaining).toInt()
    val count = super.read(buffer, offset, allowed)
    if (count > 0) remaining -= count.toLong()
    return count
  }
}
