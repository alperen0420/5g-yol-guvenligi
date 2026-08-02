import 'package:flutter_test/flutter_test.dart';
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
}
