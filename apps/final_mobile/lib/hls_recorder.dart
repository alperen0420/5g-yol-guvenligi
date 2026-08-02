import 'dart:io';

import 'package:ffmpeg_kit_flutter_new_https/ffmpeg_kit.dart';
import 'package:ffmpeg_kit_flutter_new_https/return_code.dart';
import 'package:http/http.dart' as http;
import 'package:path_provider/path_provider.dart';

class HlsRecorder {
  Future<HlsRecording> record(
    Uri masterUrl, {
    required bool preferHighQuality,
    Duration maximumDuration = const Duration(minutes: 5),
  }) async {
    final variant = await _selectVariant(
      masterUrl,
      preferHighQuality: preferHighQuality,
    );
    final directory = await getApplicationDocumentsDirectory();
    final timestamp = DateTime.now().toUtc().toIso8601String().replaceAll(
      ':',
      '-',
    );
    final output = File('${directory.path}/teknofest_kayit_$timestamp.mp4');
    final command = <String>[
      '-y',
      '-protocol_whitelist',
      _quote('file,http,https,tcp,tls,crypto'),
      '-i',
      _quote(variant.url.toString()),
      '-t',
      maximumDuration.inSeconds.toString(),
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

    final session = await FFmpegKit.execute(command);
    final returnCode = await session.getReturnCode();
    if (!ReturnCode.isSuccess(returnCode)) {
      await output.delete().catchError((_) => output);
      final log = await session.getOutput();
      throw StateError(
        'HLS kaydı MP4 dosyasına dönüştürülemedi: ${log ?? 'FFmpeg hatası'}',
      );
    }
    if (!await output.exists() || await output.length() == 0) {
      throw StateError('HLS kaydı boş bir MP4 dosyası üretti.');
    }
    return HlsRecording(
      file: output,
      sourceUrl: variant.url,
      resolution: variant.resolution,
      bandwidth: variant.bandwidth,
    );
  }

  Future<HlsVariant> _selectVariant(
    Uri masterUrl, {
    required bool preferHighQuality,
  }) async {
    try {
      final response = await http
          .get(masterUrl)
          .timeout(const Duration(seconds: 15));
      if (response.statusCode < 200 || response.statusCode >= 300) {
        return HlsVariant(url: masterUrl);
      }
      final variants = parseMasterPlaylist(masterUrl, response.body);
      if (variants.isEmpty) {
        return HlsVariant(url: masterUrl);
      }
      variants.sort(
        (first, second) => first.bandwidth.compareTo(second.bandwidth),
      );
      return preferHighQuality ? variants.last : variants.first;
    } catch (_) {
      return HlsVariant(url: masterUrl);
    }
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
        if (!candidate.startsWith('#')) {
          location = candidate;
        }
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

  static String _quote(String value) =>
      '"${value.replaceAll('\\', '\\\\').replaceAll('"', '\\"')}"';
}

class HlsRecording {
  const HlsRecording({
    required this.file,
    required this.sourceUrl,
    this.resolution,
    this.bandwidth = 0,
  });

  final File file;
  final Uri sourceUrl;
  final String? resolution;
  final int bandwidth;

  String get qualityLabel {
    final resolutionText = resolution ?? 'adaptif';
    if (bandwidth <= 0) return resolutionText;
    return '$resolutionText · ${(bandwidth / 1000000).toStringAsFixed(2)} Mbit/sn';
  }
}

class HlsVariant {
  const HlsVariant({required this.url, this.bandwidth = 0, this.resolution});

  final Uri url;
  final int bandwidth;
  final String? resolution;
}
