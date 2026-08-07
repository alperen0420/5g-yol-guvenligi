import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;

class FinalApiClient {
  FinalApiClient({required String baseUrl, http.Client? httpClient})
    : _baseUrl = _normalizeBaseUrl(baseUrl),
      _http = httpClient ?? http.Client();

  final http.Client _http;
  String _baseUrl;
  String? sessionToken;

  static const requestTimeout = Duration(seconds: 30);
  static const uploadTimeout = Duration(minutes: 5);

  String get baseUrl => _baseUrl;

  set baseUrl(String value) {
    _baseUrl = _normalizeBaseUrl(value);
  }

  Future<Map<String, dynamic>> health() =>
      _get('/health', authenticated: false);

  Future<Map<String, dynamic>> startMobileAuth(String phoneNumber) => _postJson(
    '/api/v1/auth/start',
    {'phoneNumber': phoneNumber, 'clientMode': 'mobile'},
    authenticated: false,
  );

  Future<Map<String, dynamic>> exchangeMobileTicket(String ticket) async {
    final response = await _postJson('/api/v1/auth/mobile/exchange', {
      'ticket': ticket,
    }, authenticated: false);
    sessionToken = response['sessionToken'] as String?;
    return response;
  }

  Future<Map<String, dynamic>> session() => _get('/api/v1/session');

  Future<Map<String, dynamic>> createQod({int durationSeconds = 300}) =>
      _postJson('/api/v1/qod/sessions', {'duration': durationSeconds});

  Future<Map<String, dynamic>> streamInfo() => _get('/api/v1/stream');

  Future<Map<String, dynamic>> uploadVideo(File file) async {
    final request = http.MultipartRequest('POST', _uri('/api/v1/videos'));
    request.headers.addAll(_headers(authenticated: true));
    request.files.add(await http.MultipartFile.fromPath('file', file.path));
    final response = await _http.send(request).timeout(uploadTimeout);
    final body = await response.stream.bytesToString();
    final decoded = _decodeResponse(response.statusCode, body);
    if (response.statusCode != HttpStatus.accepted) {
      throw ApiException(
        response.statusCode,
        'Video yüklemesinde HTTP 202 bekleniyordu.',
      );
    }
    final runId = decoded['runId'];
    if (runId is! String || runId.isEmpty) {
      throw const ApiException(
        HttpStatus.accepted,
        '202 yanıtında runId bulunamadı.',
      );
    }
    return decoded;
  }

  Future<Map<String, dynamic>> runStatus(String runId) =>
      _get('/api/v1/runs/${Uri.encodeComponent(runId)}');

  Future<Map<String, dynamic>> runResults(String runId) =>
      _get('/api/v1/runs/${Uri.encodeComponent(runId)}/results');

  Future<Map<String, dynamic>> trace() => _get('/api/v1/trace');

  Future<void> logout() async {
    final response = await _http.delete(
      _uri('/api/v1/session'),
      headers: _headers(authenticated: true),
    );
    if (response.statusCode != HttpStatus.noContent) {
      _decodeResponse(response.statusCode, response.body);
    }
    sessionToken = null;
  }

  void close() => _http.close();

  Future<Map<String, dynamic>> _get(
    String path, {
    bool authenticated = true,
  }) async {
    final response = await _http
        .get(_uri(path), headers: _headers(authenticated: authenticated))
        .timeout(requestTimeout);
    return _decodeResponse(response.statusCode, response.body);
  }

  Future<Map<String, dynamic>> _postJson(
    String path,
    Map<String, dynamic> payload, {
    bool authenticated = true,
  }) async {
    final response = await _http
        .post(
          _uri(path),
          headers: {
            ..._headers(authenticated: authenticated),
            HttpHeaders.contentTypeHeader: 'application/json',
          },
          body: jsonEncode(payload),
        )
        .timeout(requestTimeout);
    return _decodeResponse(response.statusCode, response.body);
  }

  Uri _uri(String path) => Uri.parse('$_baseUrl$path');

  Map<String, String> _headers({required bool authenticated}) {
    final headers = <String, String>{
      HttpHeaders.acceptHeader: 'application/json',
    };
    if (authenticated) {
      final token = sessionToken;
      if (token == null || token.isEmpty) {
        throw const ApiException(
          401,
          'Number Verification oturumu bulunamadi.',
        );
      }
      headers[HttpHeaders.authorizationHeader] = 'Bearer $token';
    }
    return headers;
  }

  static Map<String, dynamic> _decodeResponse(int statusCode, String body) {
    Object? payload;
    if (body.trim().isNotEmpty) {
      try {
        payload = jsonDecode(body);
      } on FormatException {
        payload = body;
      }
    }
    if (statusCode < 200 || statusCode >= 300) {
      var message = 'Sunucu istegi basarisiz oldu.';
      if (payload is Map<String, dynamic>) {
        message =
            payload['detail']?.toString() ??
            payload['message']?.toString() ??
            message;
      } else if (payload != null) {
        message = payload.toString();
      }
      throw ApiException(statusCode, message);
    }
    if (payload == null) {
      return <String, dynamic>{};
    }
    if (payload is! Map<String, dynamic>) {
      throw ApiException(statusCode, 'Sunucu beklenmeyen bir yanit dondurdu.');
    }
    return payload;
  }

  static String _normalizeBaseUrl(String value) {
    var result = value.trim();
    while (result.endsWith('/')) {
      result = result.substring(0, result.length - 1);
    }
    final uri = Uri.tryParse(result);
    if (uri == null || !uri.hasScheme || uri.host.isEmpty) {
      throw const FormatException(
        'Sunucu adresi http:// veya https:// ile baslamalidir.',
      );
    }
    return result;
  }
}

class ApiException implements Exception {
  const ApiException(this.statusCode, this.message);

  final int statusCode;
  final String message;

  @override
  String toString() => message;
}
