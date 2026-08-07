import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:yol_guvenligi_final/api_client.dart';

void main() {
  test('mobile NV uses auth/start, ticket exchange and bearer session', () async {
    final requests = <http.Request>[];
    final client = MockClient((request) async {
      requests.add(request);
      return switch (request.url.path) {
        '/api/v1/auth/start' => http.Response(
          jsonEncode({
            'authorizationUrl': 'https://gateway.example.test/authorize',
            'flowId': 'flow-1',
            'correlationId': 'correlation-1',
          }),
          200,
          headers: {HttpHeaders.contentTypeHeader: 'application/json'},
        ),
        '/api/v1/auth/mobile/exchange' => http.Response(
          jsonEncode({
            'sessionToken': 'session-token',
            'authenticated': true,
            'verified': true,
            'phoneNumber': '+905551112233',
            'flowId': 'flow-1',
            'correlationId': 'correlation-1',
            'tokenExpired': false,
          }),
          200,
          headers: {HttpHeaders.contentTypeHeader: 'application/json'},
        ),
        '/api/v1/session' => http.Response(
          jsonEncode({'authenticated': true, 'verified': true}),
          200,
          headers: {HttpHeaders.contentTypeHeader: 'application/json'},
        ),
        _ => http.Response('not found', 404),
      };
    });
    final api = FinalApiClient(
      baseUrl: 'https://vm.example.test',
      httpClient: client,
    );

    await api.startMobileAuth('+905551112233');
    await api.exchangeMobileTicket('single-use-ticket-1234567890');
    await api.session();

    expect(
      jsonDecode(requests[0].body),
      {'phoneNumber': '+905551112233', 'clientMode': 'mobile'},
    );
    expect(requests[1].url.path, '/api/v1/auth/mobile/exchange');
    expect(requests[2].headers[HttpHeaders.authorizationHeader],
        'Bearer session-token');
  });

  test('upload is accepted only with HTTP 202 and a runId', () async {
    final directory = await Directory.systemTemp.createTemp('final-mobile-test-');
    addTearDown(() => directory.delete(recursive: true));
    final file = File('${directory.path}/recording.mp4')
      ..writeAsBytesSync(<int>[0, 0, 0, 24, ...'ftypisom'.codeUnits]);
    final api = FinalApiClient(
      baseUrl: 'https://vm.example.test',
      httpClient: MockClient(
        (_) async => http.Response(
          jsonEncode({'runId': 'run-42', 'status': 'PROCESSING'}),
          202,
          headers: {HttpHeaders.contentTypeHeader: 'application/json'},
        ),
      ),
    )..sessionToken = 'session-token';

    final response = await api.uploadVideo(file);

    expect(response['runId'], 'run-42');
  });

  test('upload rejects HTTP 202 without a runId', () async {
    final directory = await Directory.systemTemp.createTemp('final-mobile-test-');
    addTearDown(() => directory.delete(recursive: true));
    final file = File('${directory.path}/recording.mp4')
      ..writeAsBytesSync(<int>[0, 0, 0, 24, ...'ftypisom'.codeUnits]);
    final api = FinalApiClient(
      baseUrl: 'https://vm.example.test',
      httpClient: MockClient(
        (_) async => http.Response(
          jsonEncode({'status': 'PROCESSING'}),
          202,
          headers: {HttpHeaders.contentTypeHeader: 'application/json'},
        ),
      ),
    )..sessionToken = 'session-token';

    await expectLater(
      api.uploadVideo(file),
      throwsA(
        isA<ApiException>()
            .having((error) => error.statusCode, 'statusCode', 202)
            .having((error) => error.message, 'message', contains('runId')),
      ),
    );
  });

  test('upload rejects a non-202 success response', () async {
    final directory = await Directory.systemTemp.createTemp('final-mobile-test-');
    addTearDown(() => directory.delete(recursive: true));
    final file = File('${directory.path}/recording.mp4')
      ..writeAsBytesSync(<int>[0, 0, 0, 24, ...'ftypisom'.codeUnits]);
    final api = FinalApiClient(
      baseUrl: 'https://vm.example.test',
      httpClient: MockClient(
        (_) async => http.Response(
          jsonEncode({'runId': 'run-42', 'status': 'PROCESSING'}),
          200,
          headers: {HttpHeaders.contentTypeHeader: 'application/json'},
        ),
      ),
    )..sessionToken = 'session-token';

    await expectLater(
      api.uploadVideo(file),
      throwsA(
        isA<ApiException>()
            .having((error) => error.statusCode, 'statusCode', 200)
            .having((error) => error.message, 'message', contains('HTTP 202')),
      ),
    );
  });
}
