package com.aliothmoon.maafw.update

import com.aliothmoon.maafw.MaaDispatchers
import com.aliothmoon.maafw.R
import com.aliothmoon.maafw.constant.AppPaths
import com.aliothmoon.maafw.constant.MiscConstants
import com.aliothmoon.maafw.i18n.UiText
import com.aliothmoon.maafw.i18n.uiTextOf
import com.aliothmoon.maafw.util.HttpClientHelper
import com.aliothmoon.maafw.util.await
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import okhttp3.Call
import okhttp3.ConnectionPool
import okhttp3.Dispatcher
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import timber.log.Timber
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.io.RandomAccessFile
import java.nio.ByteBuffer
import java.nio.channels.FileChannel
import java.nio.file.AtomicMoveNotSupportedException
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.security.MessageDigest
import java.util.Collections
import java.util.Locale
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicLong
import java.util.concurrent.atomic.AtomicReference
import kotlin.coroutines.coroutineContext

class OkHttpUpdateDownloader(
    private val helper: HttpClientHelper,
) {

    private val mutex = Mutex()

    suspend fun download(
        update: ResolvedUpdate,
        onProgress: (downloadedBytes: Long, totalBytes: Long) -> Unit = { _, _ -> },
    ): UpdateDownloadResult = mutex.withLock {
        withContext(MaaDispatchers.IO) {
            downloadLocked(update, onProgress)
        }
    }

    private suspend fun downloadLocked(
        update: ResolvedUpdate,
        onProgress: (downloadedBytes: Long, totalBytes: Long) -> Unit,
    ): UpdateDownloadResult {
        val url = try {
            update.downloadUrl.toHttpUrl()
        } catch (_: IllegalArgumentException) {
            return failed(UpdateDownloadFailure.INVALID_URL)
        }
        if (!url.isHttps) {
            return failed(UpdateDownloadFailure.INVALID_URL)
        }

        val expectedDigest = normalizeDigest(update.sha256)
            ?: return failed(UpdateDownloadFailure.INVALID_DIGEST)
        val target = targetFile(update, expectedDigest)
        val part = File(target.path + PART_EXTENSION)
        val activeCalls = Collections.synchronizedSet(mutableSetOf<Call>())
        try {
            if (target.isFile && digestOf(target) == expectedDigest) {
                return downloaded(update, target, expectedDigest)
            }
            if (!prepareDirectory()) {
                return failed(UpdateDownloadFailure.STORAGE)
            }
            if (target.isFile && !target.delete()) {
                return failed(UpdateDownloadFailure.STORAGE)
            }

            // Probe Range support with a 1-byte GET (works even when HEAD is blocked,
            // and streams directly without a second request if server ignores Range and returns 200).
            val probeCall = helper.rawClient().newCall(buildRangeRequest(url, 0L, 0L))
            activeCalls.add(probeCall)
            val probeOutcome: ProbeOutcome = try {
                probeCall.await().use { response ->
                    when (val code = response.code) {
                        HTTP_OK -> {
                            val actualDigest = streamResponseToFile(response, part, onProgress)
                            ProbeOutcome.AlreadyCompleted(actualDigest)
                        }

                        HTTP_PARTIAL_CONTENT -> {
                            val totalLength = parseContentRangeTotal(response.header("Content-Range"))
                            val resolvedUrl = response.request.url.takeIf { it.isHttps } ?: url
                            if (totalLength != null && totalLength >= MIN_PARALLEL_BYTES) {
                                ProbeOutcome.Parallel(resolvedUrl, totalLength)
                            } else {
                                ProbeOutcome.SingleStream(resolvedUrl)
                            }
                        }

                        HTTP_RANGE_NOT_SATISFIABLE -> ProbeOutcome.SingleStream(url)

                        else -> throw UpdateDownloadException(
                            UpdateDownloadFailure.HTTP,
                            "HTTP $code",
                            detail = uiTextOf(R.string.update_detail_http_status, code),
                        )
                    }
                }
            } finally {
                activeCalls.remove(probeCall)
            }

            val actualDigest = when (probeOutcome) {
                is ProbeOutcome.AlreadyCompleted -> probeOutcome.sha256
                is ProbeOutcome.SingleStream -> downloadSingleStream(
                    url = probeOutcome.url,
                    part = part,
                    activeCalls = activeCalls,
                    onProgress = onProgress,
                )

                is ProbeOutcome.Parallel -> {
                    Timber.tag("UpdateDownload").i(
                        "Starting %d-stream HTTP/1.1 download (%d bytes)",
                        PARALLEL_STREAMS,
                        probeOutcome.totalLength,
                    )
                    try {
                        downloadParallel(
                            originalUrl = url,
                            resolvedUrl = probeOutcome.resolvedUrl,
                            totalLength = probeOutcome.totalLength,
                            part = part,
                            activeCalls = activeCalls,
                            onProgress = onProgress,
                        )
                        digestOf(part)
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: UpdateDownloadException) {
                        if (e.failure == UpdateDownloadFailure.STORAGE) throw e
                        Timber.tag("UpdateDownload").w(
                            e,
                            "Parallel download failed (%s), falling back to single stream",
                            e.message,
                        )
                        part.delete()
                        downloadSingleStream(
                            url = url,
                            part = part,
                            activeCalls = activeCalls,
                            onProgress = onProgress,
                        )
                    } catch (e: IOException) {
                        Timber.tag("UpdateDownload").w(
                            e,
                            "Parallel download I/O error, falling back to single stream",
                        )
                        part.delete()
                        downloadSingleStream(
                            url = url,
                            part = part,
                            activeCalls = activeCalls,
                            onProgress = onProgress,
                        )
                    }
                }
            }

            if (actualDigest != expectedDigest) {
                throw UpdateDownloadException(
                    UpdateDownloadFailure.DIGEST_MISMATCH,
                    "SHA-256 mismatch: expected $expectedDigest, got $actualDigest",
                    detail = uiTextOf(
                        R.string.update_download_detail_digest,
                        expectedDigest,
                        actualDigest,
                    ),
                )
            }
            move(part, target)
            return downloaded(update, target, actualDigest)
        } catch (e: CancellationException) {
            cancelAll(activeCalls)
            throw e
        } catch (e: UpdateDownloadException) {
            cancelAll(activeCalls)
            return failed(e.failure, e.detail, e.message)
        } catch (_: SecurityException) {
            cancelAll(activeCalls)
            return failed(UpdateDownloadFailure.STORAGE)
        } catch (_: IOException) {
            cancelAll(activeCalls)
            return failed(UpdateDownloadFailure.NETWORK)
        } catch (e: Exception) {
            cancelAll(activeCalls)
            return failed(UpdateDownloadFailure.UNKNOWN, logMessage = e.message)
        } finally {
            part.delete()
        }
    }

    private suspend fun downloadSingleStream(
        url: HttpUrl,
        part: File,
        activeCalls: MutableSet<Call>,
        onProgress: (downloadedBytes: Long, totalBytes: Long) -> Unit,
    ): String {
        val call = helper.rawClient().newCall(buildRequest(url))
        activeCalls.add(call)
        return try {
            call.await().use { response ->
                val code = response.code
                if (code != HTTP_OK) {
                    throw UpdateDownloadException(
                        UpdateDownloadFailure.HTTP,
                        "HTTP $code",
                        detail = uiTextOf(R.string.update_detail_http_status, code),
                    )
                }
                streamResponseToFile(response, part, onProgress)
            }
        } finally {
            activeCalls.remove(call)
        }
    }

    private suspend fun streamResponseToFile(
        response: Response,
        part: File,
        onProgress: (downloadedBytes: Long, totalBytes: Long) -> Unit,
    ): String {
        val totalLength = response.body.contentLength()
        val digest = MessageDigest.getInstance(SHA_256)
        var downloadedBytes = 0L
        var lastProgressBytes = 0L
        var lastProgressAt = System.nanoTime()
        onProgress(0L, totalLength)

        val input = response.body.byteStream()
        FileOutputStream(part).use { out ->
            val buffer = ByteArray(BUFFER_SIZE)
            while (true) {
                coroutineContext.ensureActive()
                val read = input.read(buffer)
                if (read < 0) break
                if (read == 0) continue
                out.write(buffer, 0, read)
                digest.update(buffer, 0, read)
                downloadedBytes += read
                val now = System.nanoTime()
                if (now - lastProgressAt >= PROGRESS_INTERVAL_NANOS || downloadedBytes == totalLength) {
                    onProgress(downloadedBytes, totalLength)
                    lastProgressBytes = downloadedBytes
                    lastProgressAt = now
                }
            }
        }

        if (totalLength >= 0 && downloadedBytes != totalLength) {
            throw UpdateDownloadException(
                UpdateDownloadFailure.NETWORK,
                "ended at $downloadedBytes of $totalLength bytes",
                detail = uiTextOf(
                    R.string.update_download_detail_bytes,
                    downloadedBytes.toString(),
                    totalLength.toString(),
                ),
            )
        }
        if (downloadedBytes != lastProgressBytes) {
            onProgress(downloadedBytes, totalLength)
        }
        return hex(digest.digest())
    }

    private suspend fun downloadParallel(
        originalUrl: HttpUrl,
        resolvedUrl: HttpUrl,
        totalLength: Long,
        part: File,
        activeCalls: MutableSet<Call>,
        onProgress: (downloadedBytes: Long, totalBytes: Long) -> Unit,
    ) {
        val chunks = ConcurrentLinkedQueue<ByteChunk>()
        var start = 0L
        while (start < totalLength) {
            val end = minOf(start + CHUNK_SIZE - 1L, totalLength - 1L)
            chunks.add(ByteChunk(start, end))
            start = end + 1L
        }
        val workerCount = minOf(PARALLEL_STREAMS, chunks.size)

        // Force HTTP/1.1 so each Range worker uses its own TCP connection instead of
        // multiplexing all streams onto a single congested HTTP/2 socket.
        val parallelDispatcher = Dispatcher().apply {
            maxRequests = PARALLEL_STREAMS * 2
            maxRequestsPerHost = PARALLEL_STREAMS * 2
        }
        val parallelPool = ConnectionPool(PARALLEL_STREAMS + 2, 1, TimeUnit.MINUTES)
        val parallelClient = helper.rawClient().newBuilder()
            .protocols(listOf(Protocol.HTTP_1_1))
            .dispatcher(parallelDispatcher)
            .connectionPool(parallelPool)
            .connectTimeout(20, TimeUnit.SECONDS)
            .readTimeout(30, TimeUnit.SECONDS)
            .build()

        val activeUrl = AtomicReference(resolvedUrl)
        val downloadedBytes = AtomicLong(0L)
        val progressLock = Any()
        var lastReportedBytes = 0L
        var lastProgressAt = System.nanoTime()

        fun reportProgress(current: Long, force: Boolean) {
            synchronized(progressLock) {
                val now = System.nanoTime()
                if (force || now - lastProgressAt >= PROGRESS_INTERVAL_NANOS || current >= totalLength) {
                    val clamped = minOf(current, totalLength)
                    if (clamped > lastReportedBytes || (force && clamped != lastReportedBytes)) {
                        onProgress(clamped, totalLength)
                        lastReportedBytes = clamped
                        lastProgressAt = now
                    }
                }
            }
        }

        onProgress(0L, totalLength)

        try {
            RandomAccessFile(part, "rw").use { raf ->
                try {
                    raf.setLength(totalLength)
                } catch (e: IOException) {
                    throw UpdateDownloadException(
                        UpdateDownloadFailure.STORAGE,
                        "Cannot allocate update file ($totalLength bytes)",
                        cause = e,
                    )
                }
                val channel = raf.channel
                coroutineScope {
                    val workers = List(workerCount) {
                        async(MaaDispatchers.IO) {
                            val buffer = ByteArray(BUFFER_SIZE)
                            while (true) {
                                coroutineContext.ensureActive()
                                val chunk = chunks.poll() ?: break
                                downloadChunkWithRetry(
                                    client = parallelClient,
                                    originalUrl = originalUrl,
                                    activeUrl = activeUrl,
                                    chunk = chunk,
                                    channel = channel,
                                    buffer = buffer,
                                    activeCalls = activeCalls,
                                    onBytesWritten = { count ->
                                        val nowBytes = downloadedBytes.addAndGet(count.toLong())
                                        reportProgress(nowBytes, force = false)
                                    },
                                )
                            }
                        }
                    }
                    workers.awaitAll()
                }
            }

            val totalDownloaded = downloadedBytes.get()
            if (totalDownloaded != totalLength || part.length() != totalLength) {
                throw UpdateDownloadException(
                    UpdateDownloadFailure.NETWORK,
                    "ended at $totalDownloaded of $totalLength bytes",
                    detail = uiTextOf(
                        R.string.update_download_detail_bytes,
                        totalDownloaded.toString(),
                        totalLength.toString(),
                    ),
                )
            }
            reportProgress(totalLength, force = true)
        } finally {
            cancelAll(activeCalls)
            runCatching { parallelPool.evictAll() }
            runCatching { parallelDispatcher.executorService.shutdown() }
        }
    }

    private suspend fun downloadChunkWithRetry(
        client: okhttp3.OkHttpClient,
        originalUrl: HttpUrl,
        activeUrl: AtomicReference<HttpUrl>,
        chunk: ByteChunk,
        channel: FileChannel,
        buffer: ByteArray,
        activeCalls: MutableSet<Call>,
        onBytesWritten: (Int) -> Unit,
    ) {
        val chunkLength = chunk.end - chunk.start + 1L
        var offset = 0L
        var lastError: Throwable? = null

        for (attempt in 1..MAX_CHUNK_RETRIES) {
            coroutineContext.ensureActive()
            val rangeStart = chunk.start + offset
            val requestUrl = activeUrl.get()
            val call = client.newCall(buildRangeRequest(requestUrl, rangeStart, chunk.end))
            activeCalls.add(call)
            val cancelHook = coroutineContext[Job]?.invokeOnCompletion { cause ->
                if (cause != null) runCatching { call.cancel() }
            }
            try {
                call.await().use { response ->
                    val code = response.code
                    if ((code == HTTP_UNAUTHORIZED || code == HTTP_FORBIDDEN) && requestUrl != originalUrl) {
                        // Signed CDN URL expired — re-resolve from the original release URL.
                        activeUrl.compareAndSet(requestUrl, originalUrl)
                        lastError = IOException("HTTP $code on signed URL, refreshing")
                    } else if (code == HTTP_TOO_MANY_REQUESTS || code >= 500) {
                        lastError = UpdateDownloadException(
                            UpdateDownloadFailure.HTTP,
                            "HTTP $code",
                            detail = uiTextOf(R.string.update_detail_http_status, code),
                        )
                    } else if (code != HTTP_PARTIAL_CONTENT) {
                        throw UpdateDownloadException(
                            UpdateDownloadFailure.HTTP,
                            "Expected HTTP 206 for Range chunk, got HTTP $code",
                            detail = uiTextOf(R.string.update_detail_http_status, code),
                        )
                    } else {
                        if (requestUrl == originalUrl && response.request.url.isHttps) {
                            activeUrl.set(response.request.url)
                        }
                        val input = response.body.byteStream()
                        while (offset < chunkLength) {
                            coroutineContext.ensureActive()
                            val read = input.read(buffer)
                            if (read < 0) break
                            if (read == 0) continue
                            val toWrite = minOf(read.toLong(), chunkLength - offset).toInt()
                            writeFully(channel, buffer, toWrite, chunk.start + offset)
                            offset += toWrite
                            onBytesWritten(toWrite)
                        }
                        if (offset == chunkLength) {
                            return
                        }
                        lastError = IOException("Chunk truncated at $offset/$chunkLength bytes")
                    }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: UpdateDownloadException) {
                throw e
            } catch (e: IOException) {
                lastError = e
            } finally {
                cancelHook?.dispose()
                activeCalls.remove(call)
            }

            if (attempt < MAX_CHUNK_RETRIES) {
                delay(RETRY_BACKOFF_MS * attempt)
            }
        }

        when (val error = lastError) {
            is UpdateDownloadException -> throw error
            is IOException -> throw error
            else -> throw IOException("Chunk ${chunk.start}-${chunk.end} failed after $MAX_CHUNK_RETRIES attempts")
        }
    }

    private fun writeFully(
        channel: FileChannel,
        buffer: ByteArray,
        length: Int,
        position: Long,
    ) {
        val byteBuffer = ByteBuffer.wrap(buffer, 0, length)
        var pos = position
        while (byteBuffer.hasRemaining()) {
            val written = channel.write(byteBuffer, pos)
            if (written <= 0) {
                throw IOException("Short write at offset $pos")
            }
            pos += written
        }
    }

    private fun parseContentRangeTotal(header: String?): Long? {
        if (header.isNullOrBlank()) return null
        val match = CONTENT_RANGE_PATTERN.matchEntire(header.trim()) ?: return null
        return match.groupValues[1].toLongOrNull()?.takeIf { it > 0L }
    }

    private fun cancelAll(activeCalls: MutableSet<Call>) {
        val snapshot = synchronized(activeCalls) { activeCalls.toList() }
        snapshot.forEach { runCatching { it.cancel() } }
    }

    private fun buildRequest(url: HttpUrl): Request =
        Request.Builder()
            .url(url)
            .header("User-Agent", MiscConstants.BROWSER_UA)
            .header("Accept-Encoding", "identity")
            .get()
            .build()

    private fun buildRangeRequest(url: HttpUrl, start: Long, end: Long): Request =
        Request.Builder()
            .url(url)
            .header("User-Agent", MiscConstants.BROWSER_UA)
            .header("Accept-Encoding", "identity")
            .header("Range", "bytes=$start-$end")
            .get()
            .build()

    private fun prepareDirectory(): Boolean = try {
        with(AppPaths.UPDATES_CACHE_DIR) { mkdirs() || isDirectory }
    } catch (_: SecurityException) {
        false
    }

    private fun move(source: File, target: File) {
        try {
            try {
                Files.move(
                    source.toPath(),
                    target.toPath(),
                    StandardCopyOption.REPLACE_EXISTING,
                    StandardCopyOption.ATOMIC_MOVE,
                )
            } catch (_: AtomicMoveNotSupportedException) {
                if (!source.renameTo(target)) {
                    throw UpdateDownloadException(
                        UpdateDownloadFailure.STORAGE,
                        "Cannot finalize update APK",
                    )
                }
            }
        } catch (e: SecurityException) {
            throw UpdateDownloadException(
                UpdateDownloadFailure.STORAGE,
                "Cannot finalize update APK",
                cause = e,
            )
        } catch (e: IOException) {
            throw UpdateDownloadException(
                UpdateDownloadFailure.STORAGE,
                "Cannot finalize update APK",
                cause = e,
            )
        }
    }

    private fun targetFile(
        update: ResolvedUpdate,
        expectedDigest: String,
    ): File {
        val identity = expectedDigest.takeLast(DIGEST_FILE_SUFFIX_LENGTH)
        val safeVersion = update.version.replace(UNSAFE_FILE_NAME, "_")
            .take(MAX_VERSION_LENGTH)
            .ifBlank { "unknown" }
        return File(AppPaths.UPDATES_CACHE_DIR, "maafw-${safeVersion}-${identity}.apk")
    }

    private fun digestOf(file: File): String = try {
        file.inputStream().use { input ->
            val digest = MessageDigest.getInstance(SHA_256)
            val buffer = ByteArray(BUFFER_SIZE)
            while (true) {
                val read = input.read(buffer)
                if (read < 0) break
                digest.update(buffer, 0, read)
            }
            hex(digest.digest())
        }
    } catch (e: IOException) {
        throw UpdateDownloadException(
            UpdateDownloadFailure.STORAGE,
            "Cannot verify downloaded update APK",
            cause = e,
        )
    }

    private fun normalizeDigest(raw: String?): String? {
        val value = raw?.trim().orEmpty()
        if (value.isBlank()) return null
        val digest = value.replaceFirst(DIGEST_PREFIX_PATTERN, "").lowercase(Locale.US)
        return digest.takeIf(DIGEST_PATTERN::matches)
    }

    private fun downloaded(
        update: ResolvedUpdate,
        file: File,
        sha256: String,
    ): UpdateDownloadResult.Downloaded = UpdateDownloadResult.Downloaded(
        DownloadedUpdate(
            version = update.version,
            file = file,
            sha256 = sha256,
        ),
    )

    private fun failed(
        reason: UpdateDownloadFailure,
        detail: UiText? = null,
        logMessage: String? = null,
    ): UpdateDownloadResult.Failed {
        if (logMessage != null) Timber.tag("UpdateDownload").w("%s: %s", reason.name, logMessage)
        return UpdateDownloadResult.Failed(reason, detail)
    }

    private fun hex(value: ByteArray): String = value.joinToString("") {
        String.format(Locale.US, "%02x", it)
    }

    private data class ByteChunk(val start: Long, val end: Long)

    private sealed interface ProbeOutcome {
        data class AlreadyCompleted(val sha256: String) : ProbeOutcome
        data class SingleStream(val url: HttpUrl) : ProbeOutcome
        data class Parallel(val resolvedUrl: HttpUrl, val totalLength: Long) : ProbeOutcome
    }

    private class UpdateDownloadException(
        val failure: UpdateDownloadFailure,
        override val message: String,
        val detail: UiText? = null,
        override val cause: Throwable? = null,
    ) : Exception(message, cause)

    private companion object {
        const val BUFFER_SIZE = 64 * 1024
        const val PARALLEL_STREAMS = 8
        const val CHUNK_SIZE = 1024L * 1024L
        const val MIN_PARALLEL_BYTES = 2L * 1024L * 1024L
        const val MAX_CHUNK_RETRIES = 3
        const val RETRY_BACKOFF_MS = 500L
        const val PART_EXTENSION = ".part"
        const val PROGRESS_INTERVAL_NANOS = 250_000_000L
        const val SHA_256 = "SHA-256"
        const val DIGEST_FILE_SUFFIX_LENGTH = 16
        const val MAX_VERSION_LENGTH = 48
        const val HTTP_OK = 200
        const val HTTP_PARTIAL_CONTENT = 206
        const val HTTP_UNAUTHORIZED = 401
        const val HTTP_FORBIDDEN = 403
        const val HTTP_RANGE_NOT_SATISFIABLE = 416
        const val HTTP_TOO_MANY_REQUESTS = 429
        val CONTENT_RANGE_PATTERN = Regex("""^bytes\s+0-0/(\d+)$""", RegexOption.IGNORE_CASE)
        val DIGEST_PREFIX_PATTERN = Regex("""^sha256:""", RegexOption.IGNORE_CASE)
        val DIGEST_PATTERN = Regex("""^[0-9a-f]{64}$""")
        val UNSAFE_FILE_NAME = Regex("""[^A-Za-z0-9._-]""")
    }
}
