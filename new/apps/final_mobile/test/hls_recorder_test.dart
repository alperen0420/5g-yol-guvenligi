import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:yol_guvenligi_final/hls_recorder.dart';

void main() {
  test('master playlist variants are resolved and ordered by bandwidth', () {
    final variants = HlsRecorder.parseMasterPlaylist(
      Uri.parse('https://stream.example.test/live/master.m3u8'),
      '''
#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=289282,RESOLUTION=426x240
low/index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=9155202,RESOLUTION=1920x1080
high/index.m3u8
''',
    )..sort((first, second) => first.bandwidth.compareTo(second.bandwidth));

    expect(variants, hasLength(2));
    expect(variants.first.resolution, '426x240');
    expect(
      variants.last.url.toString(),
      'https://stream.example.test/live/high/index.m3u8',
    );
  });

  test('high quality requires both successful QoD and enough throughput', () {
    final low = HlsVariant(
      url: Uri.parse('https://stream.example.test/low/index.m3u8'),
      bandwidth: 300000,
      resolution: '426x240',
    );
    final high = HlsVariant(
      url: Uri.parse('https://stream.example.test/high/index.m3u8'),
      bandwidth: 9000000,
      resolution: '1920x1080',
    );

    expect(
      HlsRecorder.selectVariant(
        [low, high],
        qodSucceeded: false,
        measuredThroughputBps: 50000000,
      ),
      same(low),
    );
    expect(
      HlsRecorder.selectVariant(
        [low, high],
        qodSucceeded: true,
        measuredThroughputBps: 8000000,
      ),
      same(low),
    );
    expect(
      HlsRecorder.selectVariant(
        [low, high],
        qodSucceeded: true,
        measuredThroughputBps: 12000000,
      ),
      same(high),
    );
  });

  test('inspection downloads a real HLS segment for throughput', () async {
    final requestedPaths = <String>[];
    String? segmentRange;
    final client = MockClient((request) async {
      requestedPaths.add(request.url.path);
      if (request.url.path.endsWith('.ts')) {
        segmentRange = request.headers[HttpHeaders.rangeHeader];
      }
      return switch (request.url.path) {
        '/live/master.m3u8' => http.Response(
          '''
#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=300000,RESOLUTION=426x240
low/index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=9000000,RESOLUTION=1920x1080
high/index.m3u8
''',
          200,
        ),
        '/live/low/index.m3u8' => http.Response(
          '#EXTM3U\n#EXTINF:4.0,\nsegment-42.ts\n',
          200,
        ),
        '/live/low/segment-42.ts' => http.Response.bytes(
          List<int>.filled(256 * 1024, 120),
          206,
        ),
        _ => http.Response('not found', 404),
      };
    });
    final recorder = HlsRecorder(httpClient: client);

    final selection = await recorder.inspect(
      Uri.parse('https://stream.example.test/live/master.m3u8'),
      qodSucceeded: true,
    );

    expect(requestedPaths, contains('/live/low/segment-42.ts'));
    expect(segmentRange, 'bytes=0-${512 * 1024 - 1}');
    expect(selection.measuredThroughputBps, greaterThan(0));
    expect(selection.variants, hasLength(2));
  });
}
