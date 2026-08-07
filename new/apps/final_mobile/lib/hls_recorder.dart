import 'dart:async';
import 'dart:io';
import 'dart:math' as math;

import 'package:ffmpeg_kit_flutter_new_https/ffmpeg_kit.dart';
import 'package:ffmpeg_kit_flutter_new_https/return_code.dart';
import 'package:http/http.dart' as http;
import 'package:path_provider/path_provider.dart';

class HlsRecorder {
  HlsRecorder({http.Client? httpClient, DateTime Function()? now})
    : _http = httpClient ?? http.Client(),
      _ownsHttpClient = httpClient == null,
      _now = now ?? DateTime.now;

  static const endToEndDeadline = Duration(minutes: 5);
  static const targetCaptureDuration = Duration(
    seconds: 113,
    milliseconds: 920,
  );
  static const _finalizationReserve = Duration(seconds: 20);
  static const _minimumCaptureDuration = Duration(seconds: 5);
  static const _probeLimitBytes = 512 * 1024;
  static const _throughputSafetyFactor = 1.25;

  final http.Client _http;
  final bool _ownsHttpClient;
  final DateTime Function() _now;

  Future<HlsSelection> inspect(
    Uri masterUrl, {
    required bool qodSucceeded,
    DateTime? deadlineAt,
  }) async {
    try {
      final masterResponse = await _http
          .get(masterUrl)
          .timeout(_boundedTimeout(deadlineAt, const Duration(seconds: 15)));
      if (!_isSuccessful(masterResponse.statusCode)) {
        throw StateError(
          'HLS master playlist HTTP ${masterResponse.statusCode} döndürdü.',
        );
      }

      final variants = parseMasterPlaylist(masterUrl, masterResponse.body)
        ..sort((first, second) => first.bandwidth.compareTo(second.bandwidth));
      if (variants.isEmpty) {
        throw StateError(
          'HLS master playlist kalite varyantı içermiyor; güvenli kalite seçilemedi.',
        );
      }

      final probeVariant = variants.first;
      final mediaResponse = await _http
          .get(probeVariant.url)
          .timeout(_boundedTimeout(deadlineAt, const Duration(seconds: 15)));
      final segments = _isSuccessful(mediaResponse.statusCode)
          ? parseMediaPlaylistSegments(probeVariant.url, mediaResponse.body)
          : const <Uri>[];
      final throughput = await _measureSegmentThroughput(
        segments.lastOrNull,
        deadlineAt: deadlineAt,
      );
      final selected = selectVariant(
        variants,
        qodSucceeded: qodSucceeded,
        measuredThroughputBps: throughput,
      );
      final high = variants.last;
      return HlsSelection(
        variant: selected,
        variants: List.unmodifiable(variants),
        measuredThroughputBps: throughput,
        qodSucceeded: qodSucceeded,
        highQualityEligible:
            qodSucceeded &&
            high.bandwidth > 0 &&
            throughput >= (high.bandwidth * _throughputSafetyFactor).ceil(),
      );
    } on TimeoutException catch (error) {
      throw StateError('HLS kalite/throughput ölçümü zaman aşımına uğradı: $error');
    } on http.ClientException catch (error) {
      throw StateError('HLS kalite/throughput ölçümü başarısız: $error');
    } on SocketException catch (error) {
      throw StateError('HLS sunucusuna erişilemedi: $error');
    }
  }

  Future<HlsRecording> record(
    Uri masterUrl, {
    required bool qodSucceeded,
    HlsSelection? selection,
    DateTime? deadlineAt,
    Duration targetDuration = targetCaptureDuration,
  }) async {
    final effectiveDeadline =
        deadlineAt ?? _now().add(HlsRecorder.endToEndDeadline);
    final selected =
        selection ??
        await inspect(
          masterUrl,
          qodSucceeded: qodSucceeded,
          deadlineAt: effectiveDeadline,
        );
    final remainingBeforeCapture = effectiveDeadline.difference(_now());
    final availableCapture = remainingBeforeCapture - _finalizationReserve;
    if (availableCapture < targetDuration ||
        availableCapture < _minimumCaptureDuration) {
      throw StateError(
        '300 saniyelik HLS → oynatılabilir MP4 süresinde 113,92 sn kayıt için yeterli zaman kalmadı.',
      );
    }
    final captureDuration = targetDuration;

    final directory = await getApplicationDocumentsDirectory();
    final timestamp = _now().toUtc().toIso8601String().replaceAll(':', '-');
    final output = File('${directory.path}/teknofest_kayit_$timestamp.mp4');
    final seconds = (captureDuration.inMicroseconds / 1000000).toStringAsFixed(3);
    final command = <String>[
      '-y',
      '-protocol_whitelist',
      _quote('file,http,https,tcp,tls,crypto'),
      '-i',
      _quote(selected.variant.url.toString()),
      '-t',
      seconds,
      '-map',
      '0:v:0',
      '-map',
      '0:a?',
      '-c',
      'copy',
      '-movflags',
      '+faststart',
      _quote(output.path),
    ].join(' ');

    try {
      final session = await FFmpegKit.execute(
        command,
      ).timeout(_remaining(effectiveDeadline));
      final returnCode = await session.getReturnCode();
      if (!ReturnCode.isSuccess(returnCode)) {
        final log = await session.getOutput();
        throw StateError(
          'HLS kaydı MP4 dosyasına dönüştürülemedi: ${log ?? 'FFmpeg hatası'}',
        );
      }
    } on TimeoutException {
      await FFmpegKit.cancel();
      await _deleteIfPresent(output);
      throw StateError(
        'HLS kaydı 300 saniyelik uçtan uca süreyi aştığı için durduruldu.',
      );
    } catch (_) {
      await _deleteIfPresent(output);
      rethrow;
    }

    if (!await output.exists() || await output.length() == 0) {
      await _deleteIfPresent(output);
      throw StateError('HLS kaydı boş bir MP4 dosyası üretti.');
    }
    if (!_now().isBefore(effectiveDeadline)) {
      await _deleteIfPresent(output);
      throw StateError(
        'MP4 dosyası 300 saniyelik uçtan uca süreden sonra hazır oldu.',
      );
    }
    return HlsRecording(
      file: output,
      sourceUrl: selected.variant.url,
      resolution: selected.variant.resolution,
      bandwidth: selected.variant.bandwidth,
      measuredThroughputBps: selected.measuredThroughputBps,
      captureDuration: captureDuration,
      deadlineAt: effectiveDeadline,
    );
  }

  Future<int> _measureSegmentThroughput(
    Uri? segmentUrl, {
    DateTime? deadlineAt,
  }) async {
    if (segmentUrl == null) return 0;
    final request = http.Request('GET', segmentUrl)
      ..headers[HttpHeaders.rangeHeader] = 'bytes=0-${_probeLimitBytes - 1}';
    final stopwatch = Stopwatch()..start();
    try {
      final response = await _http
          .send(request)
          .timeout(_boundedTimeout(deadlineAt, const Duration(seconds: 15)));
      if (response.statusCode != HttpStatus.ok &&
          response.statusCode != HttpStatus.partialContent) {
        return 0;
      }
      var bytes = 0;
      await for (final chunk in response.stream.timeout(
        _boundedTimeout(deadlineAt, const Duration(seconds: 15)),
      )) {
        bytes += chunk.length;
        if (bytes >= _probeLimitBytes) break;
      }
      stopwatch.stop();
      if (bytes == 0) return 0;
      final micros = math.max(stopwatch.elapsedMicroseconds, 1);
      return ((bytes * 8 * 1000000) / micros).round();
    } on TimeoutException {
      return 0;
    } on http.ClientException {
      return 0;
    } on SocketException {
      return 0;
    }
  }

  void close() {
    if (_ownsHttpClient) _http.close();
  }

  static HlsVariant selectVariant(
    List<HlsVariant> candidates, {
    required bool qodSucceeded,
    required int measuredThroughputBps,
  }) {
    if (candidates.isEmpty) {
      throw ArgumentError.value(candidates, 'candidates', 'boş olamaz');
    }
    final variants = [...candidates]
      ..sort((first, second) => first.bandwidth.compareTo(second.bandwidth));
    final low = variants.first;
    final high = variants.last;
    final highEnough =
        high.bandwidth > 0 &&
        measuredThroughputBps >=
            (high.bandwidth * _throughputSafetyFactor).ceil();
    return qodSucceeded && highEnough ? high : low;
  }

  static List<HlsVariant> parseMasterPlaylist(Uri masterUrl, String playlist) {
    final lines = playlist.split(RegExp(r'\r?\n'));
    final variants = <HlsVariant>[];
    for (var index = 0; index < lines.length; index += 1) {
      final info = lines[index].trim();
      if (!info.startsWith('#EXT-X-STREAM-INF:')) continue;
      String? location;
      for (var next = index + 1; next < lines.length; next += 1) {
        final candidate = lines[next].trim();
        if (candidate.isEmpty) continue;
        if (!candidate.startsWith('#')) location = candidate;
        break;
      }
      if (location == null) continue;
      final bandwidth =
          int.tryParse(
            RegExp(
                  r'(?:AVERAGE-)?BANDWIDTH=(\d+)',
                ).firstMatch(info)?.group(1) ??
                '',
          ) ??
          0;
      final resolution = RegExp(
        r'RESOLUTION=([0-9]+x[0-9]+)',
      ).firstMatch(info)?.group(1);
      variants.add(
        HlsVariant(
          url: masterUrl.resolve(location),
          bandwidth: bandwidth,
          resolution: resolution,
        ),
      );
    }
    return variants;
  }

  static List<Uri> parseMediaPlaylistSegments(
    Uri playlistUrl,
    String playlist,
  ) => [
    for (final line in playlist.split(RegExp(r'\r?\n')))
      if (line.trim().isNotEmpty && !line.trim().startsWith('#'))
        playlistUrl.resolve(line.trim()),
  ];

  Duration _boundedTimeout(DateTime? deadlineAt, Duration preferred) {
    if (deadlineAt == null) return preferred;
    final remaining = _remaining(deadlineAt);
    return remaining < preferred ? remaining : preferred;
  }

  Duration _remaining(DateTime deadlineAt) {
    final remaining = deadlineAt.difference(_now());
    if (remaining <= Duration.zero) {
      throw TimeoutException('300 saniyelik HLS → MP4 süresi doldu.');
    }
    return remaining;
  }

  static bool _isSuccessful(int statusCode) =>
      statusCode >= 200 && statusCode < 300;

  static Future<void> _deleteIfPresent(File file) async {
    try {
      if (await file.exists()) await file.delete();
    } on FileSystemException {
      // The original recording error is more useful than cleanup failure.
    }
  }

  static String _quote(String value) =>
      '"${value.replaceAll('\\', '\\\\').replaceAll('"', '\\"')}"';
}

class HlsRecording {
  const HlsRecording({
    required this.file,
    required this.sourceUrl,
    required this.captureDuration,
    required this.deadlineAt,
    this.resolution,
    this.bandwidth = 0,
    this.measuredThroughputBps = 0,
  });

  final File file;
  final Uri sourceUrl;
  final String? resolution;
  final int bandwidth;
  final int measuredThroughputBps;
  final Duration captureDuration;
  final DateTime deadlineAt;

  String get qualityLabel {
    final resolutionText = resolution ?? 'adaptif';
    final selected = bandwidth <= 0
        ? resolutionText
        : '$resolutionText · ${(bandwidth / 1000000).toStringAsFixed(2)} Mbit/sn';
    final measured = measuredThroughputBps <= 0
        ? 'throughput ölçülemedi'
        : 'ölçüm ${(measuredThroughputBps / 1000000).toStringAsFixed(2)} Mbit/sn';
    return '$selected · $measured';
  }
}

class HlsSelection {
  const HlsSelection({
    required this.variant,
    required this.variants,
    required this.measuredThroughputBps,
    required this.qodSucceeded,
    required this.highQualityEligible,
  });

  final HlsVariant variant;
  final List<HlsVariant> variants;
  final int measuredThroughputBps;
  final bool qodSucceeded;
  final bool highQualityEligible;

  String get throughputLabel => measuredThroughputBps <= 0
      ? 'ölçülemedi'
      : '${(measuredThroughputBps / 1000000).toStringAsFixed(2)} Mbit/sn';
}

class HlsVariant {
  const HlsVariant({required this.url, this.bandwidth = 0, this.resolution});

  final Uri url;
  final int bandwidth;
  final String? resolution;
}

extension<T> on List<T> {
  T? get lastOrNull => isEmpty ? null : last;
}
