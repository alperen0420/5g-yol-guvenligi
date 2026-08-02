import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:app_links/app_links.dart';
import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:share_plus/share_plus.dart';
import 'package:url_launcher/url_launcher.dart';
import 'package:video_player/video_player.dart';

import 'api_client.dart';
import 'hls_recorder.dart';

const _defaultBackendUrl = String.fromEnvironment(
  'FINAL_BACKEND_URL',
  defaultValue: 'http://10.0.2.2:8080',
);
const _tokenKey = 'final_session_token';
const _backendKey = 'final_backend_url';
const _runKey = 'final_run_id';
const _recordingKey = 'final_recording_path';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const FinalApp());
}

class FinalApp extends StatelessWidget {
  const FinalApp({super.key, this.enablePlatformServices = true});

  final bool enablePlatformServices;

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      debugShowCheckedModeBanner: false,
      title: '5G Yol Güvenliği',
      theme: ThemeData(
        colorScheme: ColorScheme.fromSeed(
          seedColor: const Color(0xFF00A98F),
          brightness: Brightness.dark,
        ),
        scaffoldBackgroundColor: const Color(0xFF09131A),
        cardTheme: const CardThemeData(
          color: Color(0xFF12232D),
          elevation: 0,
          margin: EdgeInsets.zero,
        ),
        inputDecorationTheme: const InputDecorationTheme(
          border: OutlineInputBorder(),
          filled: true,
          fillColor: Color(0xFF0C1B23),
        ),
        useMaterial3: true,
      ),
      home: FinalHomePage(enablePlatformServices: enablePlatformServices),
    );
  }
}

class FinalHomePage extends StatefulWidget {
  const FinalHomePage({super.key, required this.enablePlatformServices});

  final bool enablePlatformServices;

  @override
  State<FinalHomePage> createState() => _FinalHomePageState();
}

class _FinalHomePageState extends State<FinalHomePage> {
  final _backendController = TextEditingController(text: _defaultBackendUrl);
  final _phoneController = TextEditingController(text: '+90');
  final _storage = const FlutterSecureStorage();
  final _recorder = HlsRecorder();
  late final AppLinks _appLinks;
  late FinalApiClient _api;

  StreamSubscription<Uri>? _linkSubscription;
  Timer? _runPoller;
  VideoPlayerController? _player;
  Map<String, dynamic>? _session;
  Map<String, dynamic>? _streamInfo;
  Map<String, dynamic>? _run;
  Map<String, dynamic>? _results;
  Map<String, dynamic>? _trace;
  File? _recording;
  String? _recordingQuality;
  bool _busy = false;
  String _status = 'Hazır';

  bool get _authenticated => _session?['verified'] == true;
  bool get _runActive =>
      const {'QUEUED', 'PROCESSING'}.contains(_run?['status']);

  @override
  void initState() {
    super.initState();
    _api = FinalApiClient(baseUrl: _defaultBackendUrl);
    if (widget.enablePlatformServices) {
      _appLinks = AppLinks();
      _linkSubscription = _appLinks.uriLinkStream.listen(
        _handleAuthLink,
        onError: (Object error) =>
            _setStatus('Uygulama bağlantısı alınamadı: $error'),
      );
      unawaited(_restoreState());
    }
  }

  @override
  void dispose() {
    _runPoller?.cancel();
    _linkSubscription?.cancel();
    _player?.dispose();
    _api.close();
    _backendController.dispose();
    _phoneController.dispose();
    super.dispose();
  }

  Future<void> _restoreState() async {
    await _guarded('Oturum geri yükleniyor', () async {
      final backend = await _storage.read(key: _backendKey);
      if (backend != null && backend.isNotEmpty) {
        _backendController.text = backend;
        _api.baseUrl = backend;
      }
      _api.sessionToken = await _storage.read(key: _tokenKey);
      final recordingPath = await _storage.read(key: _recordingKey);
      if (recordingPath != null) {
        final file = File(recordingPath);
        if (await file.exists()) {
          _recording = file;
        }
      }
      if (_api.sessionToken != null) {
        try {
          _session = await _api.session();
          await _refreshTraceInternal();
          final runId = await _storage.read(key: _runKey);
          if (runId != null && runId.isNotEmpty) {
            _run = await _api.runStatus(runId);
            if (_run?['status'] == 'DONE') {
              _results = await _api.runResults(runId);
            } else if (_runActive) {
              _startRunPolling(runId);
            }
          }
        } on ApiException catch (error) {
          if (error.statusCode == 401) {
            await _clearSession();
          } else {
            rethrow;
          }
        }
      }
      final initialLink = await _appLinks.getInitialLink();
      if (initialLink != null) {
        await _handleAuthLink(initialLink);
      }
    });
  }

  Future<void> _applyBackendUrl() async {
    final value = _backendController.text;
    _api.baseUrl = value;
    await _storage.write(key: _backendKey, value: _api.baseUrl);
  }

  Future<void> _checkBackend() =>
      _guarded('VM bağlantısı denetleniyor', () async {
        await _applyBackendUrl();
        final health = await _api.health();
        _setStatus(
          health['gatewayConfigured'] == true
              ? 'VM hazır; Open Gateway yapılandırılmış.'
              : 'VM erişilebilir; Open Gateway yapılandırması eksik.',
        );
      });

  Future<void> _startVerification() => _guarded(
    'Number Verification başlatılıyor',
    () async {
      await _applyBackendUrl();
      final response = await _api.startMobileAuth(_phoneController.text.trim());
      final authorizationUrl = Uri.parse(
        response['authorizationUrl'] as String,
      );
      final opened = await launchUrl(
        authorizationUrl,
        mode: LaunchMode.externalApplication,
      );
      if (!opened) {
        throw StateError('Open Gateway doğrulama sayfası açılamadı.');
      }
      _setStatus('Doğrulama tarayıcıda devam ediyor.');
    },
  );

  Future<void> _handleAuthLink(Uri uri) async {
    if (uri.scheme != 'teknofest5g' ||
        uri.host != 'auth' ||
        uri.path != '/callback') {
      return;
    }
    if (uri.queryParameters['auth'] != 'verified') {
      _setStatus(
        'Number Verification tamamlanamadı: ${uri.queryParameters['reason'] ?? 'bilinmeyen hata'}',
      );
      return;
    }
    final ticket = uri.queryParameters['ticket'];
    if (ticket == null || ticket.isEmpty) {
      _setStatus('Doğrulama dönüşünde oturum bileti bulunamadı.');
      return;
    }
    await _guarded('Doğrulanmış oturum açılıyor', () async {
      final session = await _api.exchangeMobileTicket(ticket);
      final token = _api.sessionToken;
      if (token == null) {
        throw StateError('Sunucu mobil oturum belirteci döndürmedi.');
      }
      await _storage.write(key: _tokenKey, value: token);
      setState(() => _session = session);
      await _refreshTraceInternal();
      _setStatus('Numara doğrulandı; mobil oturum hazır.');
    });
  }

  Future<void> _requestQod() => _guarded('QoD oturumu isteniyor', () async {
    final qod = await _api.createQod();
    setState(() {
      _session = {...?_session, 'qod': qod};
    });
    await _refreshTraceInternal();
    _setStatus('QoD durumu: ${qod['qosStatus'] ?? 'REQUESTED'}');
  });

  Future<void> _loadStream() => _guarded('HLS akışı açılıyor', () async {
    final info = await _api.streamInfo();
    final url = Uri.parse(info['masterUrl'] as String);
    final previous = _player;
    final player = VideoPlayerController.networkUrl(url);
    await player.initialize();
    await player.play();
    await previous?.dispose();
    setState(() {
      _streamInfo = info;
      _player = player;
    });
    _setStatus('HLS akışı oynatılıyor.');
  });

  Future<void>
  _recordStream() => _guarded('HLS akışı MP4 olarak kaydediliyor', () async {
    final info = _streamInfo ?? await _api.streamInfo();
    final recording = await _recorder.record(
      Uri.parse(info['masterUrl'] as String),
      preferHighQuality: info['qodActive'] == true,
    );
    await _storage.write(key: _recordingKey, value: recording.file.path);
    setState(() {
      _streamInfo = info;
      _recording = recording.file;
      _recordingQuality = recording.qualityLabel;
    });
    _setStatus(
      'Kayıt hazır: ${_fileName(recording.file.path)} (${recording.qualityLabel})',
    );
  });

  Future<void> _pickMp4() => _guarded('MP4 seçiliyor', () async {
    final result = await FilePicker.platform.pickFiles(
      type: FileType.custom,
      allowedExtensions: const ['mp4'],
    );
    final path = result?.files.single.path;
    if (path == null) {
      _setStatus('Dosya seçimi iptal edildi.');
      return;
    }
    final file = File(path);
    await _storage.write(key: _recordingKey, value: file.path);
    setState(() => _recording = file);
    _setStatus('MP4 seçildi: ${_fileName(path)}');
  });

  Future<void> _shareRecording() async {
    final file = _recording;
    if (file == null) {
      _setStatus('Paylaşılacak MP4 bulunmuyor.');
      return;
    }
    await SharePlus.instance.share(
      ShareParams(
        title: 'TEKNOFEST video kaydı',
        text: '5G Yol Güvenliği final video kaydı',
        files: [XFile(file.path, mimeType: 'video/mp4')],
      ),
    );
  }

  Future<void> _uploadAndRun() => _guarded('Video VM’ye yükleniyor', () async {
    final file = _recording;
    if (file == null || !await file.exists()) {
      throw StateError('Önce HLS kaydı oluşturun veya bir MP4 seçin.');
    }
    final run = await _api.uploadVideo(file);
    final runId = run['runId'] as String;
    await _storage.write(key: _runKey, value: runId);
    setState(() {
      _run = run;
      _results = null;
    });
    await _refreshTraceInternal();
    _startRunPolling(runId);
    _setStatus('Video yüklendi; yapay zekâ analizi başladı.');
  });

  Future<void> _loadLatestRun() => _guarded('Son analiz yükleniyor', () async {
    final run = await _api.latestRun();
    final runId = run['runId'] as String;
    await _storage.write(key: _runKey, value: runId);
    setState(() => _run = run);
    if (run['status'] == 'DONE') {
      final results = await _api.runResults(runId);
      setState(() => _results = results);
    } else if (const {'QUEUED', 'PROCESSING'}.contains(run['status'])) {
      _startRunPolling(runId);
    }
  });

  void _startRunPolling(String runId) {
    _runPoller?.cancel();
    _runPoller = Timer.periodic(const Duration(seconds: 2), (_) {
      unawaited(_pollRun(runId));
    });
    unawaited(_pollRun(runId));
  }

  Future<void> _refreshTrace() =>
      _guarded('Bağlantı izleri yenileniyor', () async {
        await _refreshTraceInternal();
        _setStatus('Bağlantı izleri güncellendi.');
      });

  Future<void> _refreshTraceInternal() async {
    final trace = await _api.trace();
    if (mounted) {
      setState(() => _trace = trace);
    }
  }

  Future<void> _pollRun(String runId) async {
    try {
      final run = await _api.runStatus(runId);
      if (!mounted) return;
      setState(() => _run = run);
      if (run['status'] == 'DONE') {
        _runPoller?.cancel();
        final results = await _api.runResults(runId);
        if (!mounted) return;
        setState(() => _results = results);
        _setStatus('Analiz tamamlandı.');
      } else if (run['status'] == 'FAILED') {
        _runPoller?.cancel();
        _setStatus('Analiz başarısız: ${run['error'] ?? 'bilinmeyen hata'}');
      }
    } catch (error) {
      _runPoller?.cancel();
      _setStatus('Analiz durumu alınamadı: $error');
    }
  }

  Future<void> _logout() => _guarded('Oturum kapatılıyor', () async {
    try {
      await _api.logout();
    } finally {
      await _clearSession();
    }
    _setStatus('Oturum kapatıldı.');
  });

  Future<void> _clearSession() async {
    _api.sessionToken = null;
    await _storage.delete(key: _tokenKey);
    if (mounted) {
      setState(() {
        _session = null;
        _trace = null;
      });
    }
  }

  Future<void> _guarded(
    String progress,
    Future<void> Function() operation,
  ) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _status = progress;
    });
    try {
      await operation();
    } on FormatException catch (error) {
      _setStatus(error.message);
    } on ApiException catch (error) {
      _setStatus('Sunucu hatası (${error.statusCode}): ${error.message}');
    } catch (error) {
      _setStatus(error.toString().replaceFirst('Bad state: ', ''));
    } finally {
      if (mounted) {
        setState(() => _busy = false);
      }
    }
  }

  void _setStatus(String value) {
    if (mounted) {
      setState(() => _status = value);
    }
  }

  @override
  Widget build(BuildContext context) {
    final player = _player;
    final resultsText = _results == null
        ? null
        : const JsonEncoder.withIndent('  ').convert(_results);
    return Scaffold(
      appBar: AppBar(
        title: const Text('5G & Yapay Zekâ Yol Güvenliği'),
        actions: [
          if (_authenticated)
            IconButton(
              tooltip: 'Oturumu kapat',
              onPressed: _busy ? null : _logout,
              icon: const Icon(Icons.logout),
            ),
        ],
      ),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(16),
          children: [
            _StatusBanner(status: _status, busy: _busy),
            const SizedBox(height: 16),
            _StepCard(
              number: 1,
              title: 'VM ve Number Verification',
              child: Column(
                children: [
                  TextField(
                    controller: _backendController,
                    keyboardType: TextInputType.url,
                    decoration: const InputDecoration(
                      labelText: 'VM backend adresi',
                      hintText: 'http://sunucu-adresi',
                    ),
                  ),
                  const SizedBox(height: 12),
                  TextField(
                    controller: _phoneController,
                    keyboardType: TextInputType.phone,
                    decoration: const InputDecoration(
                      labelText: 'Telefon numarası (E.164)',
                      hintText: '+905551112233',
                    ),
                  ),
                  const SizedBox(height: 12),
                  _ButtonRow(
                    children: [
                      OutlinedButton.icon(
                        onPressed: _busy ? null : _checkBackend,
                        icon: const Icon(Icons.dns_outlined),
                        label: const Text('VM’yi denetle'),
                      ),
                      FilledButton.icon(
                        onPressed: _busy ? null : _startVerification,
                        icon: const Icon(Icons.verified_user_outlined),
                        label: Text(
                          _authenticated
                              ? 'Yeniden doğrula'
                              : 'Numarayı doğrula',
                        ),
                      ),
                    ],
                  ),
                  if (_authenticated) ...[
                    const SizedBox(height: 12),
                    _InfoLine(
                      icon: Icons.check_circle,
                      text: 'Doğrulandı: ${_session?['phoneNumber'] ?? ''}',
                    ),
                    const SizedBox(height: 6),
                    _InfoLine(
                      icon: Icons.tag,
                      text:
                          'Flow: ${_session?['flowId'] ?? '-'} · Correlation: ${_session?['correlationId'] ?? '-'}',
                    ),
                  ],
                ],
              ),
            ),
            const SizedBox(height: 12),
            _StepCard(
              number: 2,
              title: 'QoD ve HLS akışı',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  _ButtonRow(
                    children: [
                      OutlinedButton.icon(
                        onPressed: !_authenticated || _busy
                            ? null
                            : _requestQod,
                        icon: const Icon(Icons.network_check),
                        label: const Text('QoD iste'),
                      ),
                      FilledButton.icon(
                        onPressed: !_authenticated || _busy
                            ? null
                            : _loadStream,
                        icon: const Icon(Icons.play_arrow),
                        label: const Text('HLS’yi aç'),
                      ),
                    ],
                  ),
                  if (player != null && player.value.isInitialized) ...[
                    const SizedBox(height: 12),
                    ClipRRect(
                      borderRadius: BorderRadius.circular(10),
                      child: AspectRatio(
                        aspectRatio: player.value.aspectRatio,
                        child: VideoPlayer(player),
                      ),
                    ),
                    VideoProgressIndicator(player, allowScrubbing: true),
                  ],
                  if (_streamInfo != null) ...[
                    const SizedBox(height: 8),
                    _InfoLine(
                      icon: Icons.speed,
                      text: [
                        'QoD: ${_streamInfo?['qosStatus'] ?? 'etkin değil'}',
                        if ((_session?['qod'] as Map?)?['sessionId'] != null)
                          'Oturum: ${(_session?['qod'] as Map)['sessionId']}',
                      ].join(' · '),
                    ),
                  ],
                ],
              ),
            ),
            const SizedBox(height: 12),
            _StepCard(
              number: 3,
              title: 'MP4 kayıt ve paylaşım',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  _ButtonRow(
                    children: [
                      FilledButton.icon(
                        onPressed: !_authenticated || _busy
                            ? null
                            : _recordStream,
                        icon: const Icon(Icons.fiber_manual_record),
                        label: const Text('HLS’yi kaydet'),
                      ),
                      OutlinedButton.icon(
                        onPressed: _busy ? null : _pickMp4,
                        icon: const Icon(Icons.video_file_outlined),
                        label: const Text('MP4 seç'),
                      ),
                    ],
                  ),
                  if (_recording != null) ...[
                    const SizedBox(height: 12),
                    _InfoLine(
                      icon: Icons.movie_outlined,
                      text: [
                        _fileName(_recording!.path),
                        if (_recordingQuality != null) _recordingQuality,
                      ].join(' · '),
                    ),
                    const SizedBox(height: 8),
                    OutlinedButton.icon(
                      onPressed: _busy ? null : _shareRecording,
                      icon: const Icon(Icons.share_outlined),
                      label: const Text('Lifebox / paylaşım menüsü'),
                    ),
                  ],
                ],
              ),
            ),
            const SizedBox(height: 12),
            _StepCard(
              number: 4,
              title: 'Yapay zekâ analizi',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  _ButtonRow(
                    children: [
                      FilledButton.icon(
                        onPressed:
                            !_authenticated || _recording == null || _busy
                            ? null
                            : _uploadAndRun,
                        icon: const Icon(Icons.cloud_upload_outlined),
                        label: const Text('Yükle ve analiz et'),
                      ),
                      OutlinedButton.icon(
                        onPressed: !_authenticated || _busy
                            ? null
                            : _loadLatestRun,
                        icon: const Icon(Icons.refresh),
                        label: const Text('Son analizi getir'),
                      ),
                      OutlinedButton.icon(
                        onPressed: !_authenticated || _busy
                            ? null
                            : _refreshTrace,
                        icon: const Icon(Icons.receipt_long_outlined),
                        label: const Text('İzleri yenile'),
                      ),
                    ],
                  ),
                  if (_run != null) ...[
                    const SizedBox(height: 12),
                    LinearProgressIndicator(value: _runActive ? null : 1),
                    const SizedBox(height: 8),
                    _InfoLine(
                      icon: _run?['status'] == 'DONE'
                          ? Icons.task_alt
                          : _run?['status'] == 'FAILED'
                          ? Icons.error_outline
                          : Icons.hourglass_top,
                      text: 'Çalışma ${_run?['runId']}: ${_run?['status']}',
                    ),
                  ],
                  if (resultsText != null) ...[
                    const SizedBox(height: 16),
                    _ResultsPanel(results: _results!, rawJson: resultsText),
                  ],
                  if (_trace != null) ...[
                    const SizedBox(height: 16),
                    _TracePanel(trace: _trace!),
                  ],
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _StatusBanner extends StatelessWidget {
  const _StatusBanner({required this.status, required this.busy});

  final String status;
  final bool busy;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: const Color(0xFF0D2E31),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: const Color(0xFF1B6F69)),
      ),
      child: Row(
        children: [
          if (busy)
            const SizedBox(
              width: 20,
              height: 20,
              child: CircularProgressIndicator(strokeWidth: 2),
            )
          else
            const Icon(Icons.info_outline),
          const SizedBox(width: 12),
          Expanded(child: Text(status)),
        ],
      ),
    );
  }
}

class _ResultsPanel extends StatelessWidget {
  const _ResultsPanel({required this.results, required this.rawJson});

  final Map<String, dynamic> results;
  final String rawJson;

  @override
  Widget build(BuildContext context) {
    final vehicle = results['arac_bilgisi'] as Map? ?? const {};
    final detections = (results['tespitler'] as List? ?? const [])
        .whereType<Map>()
        .toList();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text('Sonuçlar', style: Theme.of(context).textTheme.titleMedium),
        const SizedBox(height: 8),
        Container(
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(
            color: const Color(0xFF0D2E31),
            borderRadius: BorderRadius.circular(10),
          ),
          child: Wrap(
            spacing: 18,
            runSpacing: 8,
            children: [
              _ResultValue(label: 'Araç tipi', value: vehicle['tip']),
              _ResultValue(label: 'Plaka', value: vehicle['plaka']),
              _ResultValue(label: 'Renk', value: vehicle['renk']),
              _ResultValue(label: 'Güven', value: vehicle['confidence_score']),
            ],
          ),
        ),
        const SizedBox(height: 10),
        Text('Tespitler (${detections.length})'),
        const SizedBox(height: 6),
        if (detections.isEmpty)
          const Text('Bu çalışmada tespit üretilmedi.')
        else
          ...detections.map(
            (detection) => ListTile(
              dense: true,
              contentPadding: EdgeInsets.zero,
              leading: const Icon(Icons.timeline, size: 20),
              title: Text('${detection['kategori']} / ${detection['etiket']}'),
              subtitle: Text('${detection['zaman_saniye']} saniye'),
              trailing: Text('${detection['confidence_score']}'),
            ),
          ),
        ExpansionTile(
          tilePadding: EdgeInsets.zero,
          title: const Text('Ham results.json'),
          children: [
            Container(
              constraints: const BoxConstraints(maxHeight: 420),
              width: double.infinity,
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                color: const Color(0xFF071015),
                borderRadius: BorderRadius.circular(10),
              ),
              child: SingleChildScrollView(
                child: SelectableText(
                  rawJson,
                  style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
                ),
              ),
            ),
          ],
        ),
      ],
    );
  }
}

class _ResultValue extends StatelessWidget {
  const _ResultValue({required this.label, required this.value});

  final String label;
  final Object? value;

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      width: 130,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(label, style: Theme.of(context).textTheme.labelSmall),
          const SizedBox(height: 2),
          Text(
            value?.toString() ?? '-',
            style: Theme.of(context).textTheme.titleSmall,
          ),
        ],
      ),
    );
  }
}

class _TracePanel extends StatelessWidget {
  const _TracePanel({required this.trace});

  final Map<String, dynamic> trace;

  @override
  Widget build(BuildContext context) {
    final items = (trace['items'] as List? ?? const [])
        .whereType<Map>()
        .toList();
    return ExpansionTile(
      tilePadding: EdgeInsets.zero,
      title: Text('Bağlantı izleri (${items.length})'),
      subtitle: Text('Correlation: ${trace['correlationId'] ?? '-'}'),
      children: [
        for (final item in items)
          ListTile(
            dense: true,
            contentPadding: EdgeInsets.zero,
            leading: const Icon(Icons.link, size: 18),
            title: Text(item['event']?.toString() ?? 'olay'),
            subtitle: Text(
              item.entries
                  .where((entry) => entry.key != 'event')
                  .map((entry) => '${entry.key}: ${entry.value}')
                  .join(' · '),
            ),
          ),
      ],
    );
  }
}

class _StepCard extends StatelessWidget {
  const _StepCard({
    required this.number,
    required this.title,
    required this.child,
  });

  final int number;
  final String title;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                CircleAvatar(radius: 15, child: Text('$number')),
                const SizedBox(width: 10),
                Expanded(
                  child: Text(
                    title,
                    style: Theme.of(context).textTheme.titleMedium,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 16),
            child,
          ],
        ),
      ),
    );
  }
}

class _ButtonRow extends StatelessWidget {
  const _ButtonRow({required this.children});

  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    return Wrap(spacing: 8, runSpacing: 8, children: children);
  }
}

class _InfoLine extends StatelessWidget {
  const _InfoLine({required this.icon, required this.text});

  final IconData icon;
  final String text;

  @override
  Widget build(BuildContext context) {
    return Row(
      children: [
        Icon(icon, size: 18, color: Theme.of(context).colorScheme.primary),
        const SizedBox(width: 8),
        Expanded(child: Text(text)),
      ],
    );
  }
}

String _fileName(String path) => path.split(Platform.pathSeparator).last;
