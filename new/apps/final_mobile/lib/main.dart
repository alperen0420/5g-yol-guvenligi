import 'dart:async';
import 'dart:io';

import 'package:app_links/app_links.dart';
import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:share_plus/share_plus.dart';
import 'package:url_launcher/url_launcher.dart';
import 'package:video_player/video_player.dart';

import 'api_client.dart';
import 'final_theme.dart';
import 'final_widgets.dart';
import 'hls_recorder.dart';
import 'workflow_state.dart';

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

class FinalApp extends StatefulWidget {
  const FinalApp({super.key, this.enablePlatformServices = true});

  final bool enablePlatformServices;

  @override
  State<FinalApp> createState() => _FinalAppState();
}

class _FinalAppState extends State<FinalApp> {
  ThemeMode _themeMode = ThemeMode.light;

  void _toggleTheme() {
    setState(() {
      _themeMode = _themeMode == ThemeMode.dark
          ? ThemeMode.light
          : ThemeMode.dark;
    });
  }

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      debugShowCheckedModeBanner: false,
      title: 'Trafik YZ',
      theme: buildFinalTheme(Brightness.light),
      darkTheme: buildFinalTheme(Brightness.dark),
      themeMode: _themeMode,
      home: FinalHomePage(
        enablePlatformServices: widget.enablePlatformServices,
        onToggleTheme: _toggleTheme,
      ),
    );
  }
}

class FinalHomePage extends StatefulWidget {
  const FinalHomePage({
    super.key,
    required this.enablePlatformServices,
    required this.onToggleTheme,
  });

  final bool enablePlatformServices;
  final VoidCallback onToggleTheme;

  @override
  State<FinalHomePage> createState() => _FinalHomePageState();
}

class _FinalHomePageState extends State<FinalHomePage> {
  final _backendController = TextEditingController(text: _defaultBackendUrl);
  final _phoneController = TextEditingController(text: '+90');
  final _storage = const FlutterSecureStorage();
  final _recorder = HlsRecorder();
  final _workflow = FinalWorkflowMachine();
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
  Map<String, dynamic>? _health;
  File? _recording;
  HlsSelection? _hlsSelection;
  DateTime? _streamStartedAt;
  String? _recordingQuality;
  int _selectedTab = 0;
  bool _busy = false;
  bool _qodAttempted = false;
  bool _qodSucceeded = false;
  bool _uploading = false;
  bool _shareMenuOpened = false;
  String _status = 'Hazır';

  bool get _authenticated => _session?['verified'] == true;
  bool get _runActive =>
      const {'QUEUED', 'PROCESSING'}.contains(_run?['status']);
  bool get _backendReady =>
      _health?['ready'] == true &&
      _health?['backendReachable'] == true &&
      _health?['gatewayReady'] == true;
  String? get _currentRunId {
    final value = _run?['runId'];
    return value is String && value.isNotEmpty ? value : null;
  }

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
    _recorder.close();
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
      try {
        final health = await _api.health();
        if (mounted) setState(() => _health = health);
      } on Object {
        // Session recovery below will provide the actionable connection error.
      }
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
          _workflow.restore(FinalWorkflowState.verified);
          final restoredQod = _qod;
          if (restoredQod != null) {
            _qodAttempted = true;
            _qodSucceeded = isSuccessfulQod(restoredQod);
            _workflow.restore(FinalWorkflowState.qod);
            if (_recording != null) {
              _workflow.restore(FinalWorkflowState.recording);
            }
          }
          await _refreshTraceInternal();
          final runId = await _storage.read(key: _runKey);
          if (runId != null && runId.isNotEmpty) {
            _run = await _api.runStatus(runId);
            if (_run?['status'] == 'DONE') {
              _results = await _api.runResults(runId);
              _workflow.restore(FinalWorkflowState.done);
            } else if (_runActive) {
              _workflow.restore(FinalWorkflowState.processing);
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
        await _processAuthLink(initialLink, guarded: false);
      } else {
        _setStatus(
          _authenticated
              ? 'Doğrulanmış oturum geri yüklendi.'
              : 'Hazır; Number Verification bekleniyor.',
        );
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
        final health = await _loadHealthInternal();
        if (health['ready'] == true) {
          _setStatus('VM ve canlı Open Gateway erişimi hazır.');
        } else {
          final detail =
              health['gatewayError'] ??
              (health['gatewayConfigured'] == true
                  ? 'Open Gateway erişilemiyor.'
                  : 'Open Gateway yapılandırması eksik.');
          _setStatus('VM erişilebilir; hazırlık kapısı kapalı: $detail');
        }
      });

  Future<Map<String, dynamic>> _loadHealthInternal() async {
    final health = await _api.health();
    if (mounted) setState(() => _health = health);
    return health;
  }

  Future<void> _startVerification() => _guarded(
    'Number Verification başlatılıyor',
    () async {
      await _applyBackendUrl();
      await _clearSession();
      final phoneNumber = normalizeE164(_phoneController.text);
      _phoneController.text = phoneNumber;
      await _loadHealthInternal();
      if (!_backendReady) {
        throw StateError(
          'Number Verification kilitli: /health backend ve Open Gateway için ready=true döndürmelidir.',
        );
      }
      final response = await _api.startMobileAuth(phoneNumber);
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

  Future<void> _handleAuthLink(Uri uri) => _processAuthLink(uri);

  Future<void> _processAuthLink(Uri uri, {bool guarded = true}) async {
    if (uri.scheme != 'teknofest5g' ||
        uri.host != 'auth' ||
        uri.path != '/callback') {
      return;
    }
    if (uri.queryParameters['auth'] != 'verified') {
      await _clearSession();
      _setStatus(
        'Number Verification tamamlanamadı: ${uri.queryParameters['reason'] ?? 'bilinmeyen hata'}',
      );
      return;
    }
    final ticket = uri.queryParameters['ticket'];
    if (ticket == null || ticket.isEmpty) {
      await _clearSession();
      _setStatus('Doğrulama dönüşünde oturum bileti bulunamadı.');
      return;
    }
    Future<void> exchangeTicket() async {
      final session = await _api.exchangeMobileTicket(ticket);
      final token = _api.sessionToken;
      if (token == null) {
        throw StateError('Sunucu mobil oturum belirteci döndürmedi.');
      }
      await _storage.write(key: _tokenKey, value: token);
      setState(() {
        _session = session;
        _qodAttempted = false;
        _qodSucceeded = false;
        _workflow.restore(FinalWorkflowState.verified);
      });
      await _refreshTraceInternal();
      _setStatus('Numara doğrulandı; mobil oturum hazır.');
    }

    if (guarded) {
      await _guarded('Doğrulanmış oturum açılıyor', exchangeTicket);
    } else {
      await exchangeTicket();
    }
  }

  Future<void> _requestQod() => _guarded('QoD oturumu isteniyor', () async {
    if (!_authenticated) {
      throw StateError('QoD için önce Number Verification tamamlanmalıdır.');
    }
    try {
      final qod = await _api.createQod(durationSeconds: 300);
      if (!isSuccessfulQod(qod)) {
        throw StateError('QoD yanıtı 201 + REQUESTED/AVAILABLE + 300 sn değil.');
      }
      setState(() {
        _session = {...?_session, 'qod': qod};
        _qodAttempted = true;
        _qodSucceeded = true;
        _streamInfo = null;
        _hlsSelection = null;
        _workflow.transition(FinalWorkflowState.qod);
      });
      await _refreshTraceInternal();
      _setStatus('QoD başarılı; throughput yeterliyse yüksek kalite açılacak.');
    } on ApiException catch (error) {
      if (error.statusCode == 401) rethrow;
      _activateLowQualityFallback(error);
    } on TimeoutException catch (error) {
      _activateLowQualityFallback(error);
    } on SocketException catch (error) {
      _activateLowQualityFallback(error);
    } on StateError catch (error) {
      _activateLowQualityFallback(error);
    }
  });

  void _activateLowQualityFallback(Object error) {
    setState(() {
      _session = {...?_session, 'qod': null};
      _qodAttempted = true;
      _qodSucceeded = false;
      _streamInfo = null;
      _hlsSelection = null;
      _workflow.transition(FinalWorkflowState.qod);
    });
    _setStatus(
      'QoD kullanılamadı; doğrulanmış NV oturumu korundu ve düşük kalite seçildi. ($error)',
    );
  }

  Future<void> _loadStream() => _guarded('HLS akışı açılıyor', () async {
    _requireQodStage();
    final info = await _api.streamInfo();
    final masterUrl = Uri.parse(info['masterUrl'] as String);
    final startedAt = DateTime.now();
    final deadlineAt = startedAt.add(HlsRecorder.endToEndDeadline);
    final selection = await _recorder.inspect(
      masterUrl,
      qodSucceeded: _qodSucceeded && info['qodActive'] == true,
      deadlineAt: deadlineAt,
    );
    final previous = _player;
    final player = VideoPlayerController.networkUrl(selection.variant.url);
    try {
      await player.initialize().timeout(_remainingUntil(deadlineAt));
      await player.play();
    } catch (_) {
      await player.dispose();
      rethrow;
    }
    await previous?.dispose();
    setState(() {
      _streamInfo = info;
      _hlsSelection = selection;
      _streamStartedAt = startedAt;
      _player = player;
    });
    _setStatus(
      'HLS ${selection.variant.resolution ?? 'tek varyant'} ile açıldı; gerçek throughput ${selection.throughputLabel}.',
    );
  });

  Future<void> _recordStream() => _guarded(
    'HLS akışı MP4 olarak kaydediliyor',
    () async {
      _requireQodStage();
      final info = _streamInfo ?? await _api.streamInfo();
      final masterUrl = Uri.parse(info['masterUrl'] as String);
      final startedAt = _streamStartedAt ?? DateTime.now();
      final deadlineAt = startedAt.add(HlsRecorder.endToEndDeadline);
      final selection =
          _hlsSelection ??
          await _recorder.inspect(
            masterUrl,
            qodSucceeded: _qodSucceeded && info['qodActive'] == true,
            deadlineAt: deadlineAt,
          );
      setState(() => _workflow.transition(FinalWorkflowState.recording));
      try {
        final recording = await _recorder.record(
          masterUrl,
          qodSucceeded: _qodSucceeded && info['qodActive'] == true,
          selection: selection,
          deadlineAt: deadlineAt,
        );
        final playableDuration = await _validatePlayableMp4(
          recording.file,
          deadlineAt: deadlineAt,
        );
        await _storage.write(key: _recordingKey, value: recording.file.path);
        setState(() {
          _streamInfo = info;
          _hlsSelection = selection;
          _streamStartedAt = startedAt;
          _recording = recording.file;
          _recordingQuality =
              '${recording.qualityLabel} · ${(playableDuration.inMilliseconds / 1000).toStringAsFixed(2)} sn';
        });
        _setStatus(
          'Oynatılabilir MP4, stream başlangıcından itibaren ${DateTime.now().difference(startedAt).inSeconds} sn içinde hazır.',
        );
      } catch (_) {
        if (mounted) setState(() => _workflow.restore(FinalWorkflowState.qod));
        rethrow;
      }
    },
  );

  void _requireQodStage() {
    if (!_authenticated) {
      throw StateError('Önce Number Verification tamamlanmalıdır.');
    }
    if (!_qodAttempted || !_workflow.qodAttempted) {
      throw StateError('Önce QoD isteği yapılmalı; hata olursa düşük kalite açılır.');
    }
  }

  Future<Duration> _validatePlayableMp4(
    File file, {
    required DateTime deadlineAt,
  }) async {
    final remaining = _remainingUntil(deadlineAt);
    final validator = VideoPlayerController.file(file);
    try {
      await validator.initialize().timeout(remaining);
      if (!validator.value.isInitialized ||
          validator.value.duration <= Duration.zero) {
        throw StateError('Üretilen MP4 oynatılabilir bir video izi içermiyor.');
      }
      if (!DateTime.now().isBefore(deadlineAt)) {
        throw TimeoutException('MP4 doğrulaması 300 saniyelik süreyi aştı.');
      }
      return validator.value.duration;
    } finally {
      await validator.dispose();
    }
  }

  Future<void> _pickMp4() => _guarded('MP4 seçiliyor', () async {
    _requireQodStage();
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
    await _validatePlayableMp4(
      file,
      deadlineAt: DateTime.now().add(const Duration(seconds: 30)),
    );
    await _storage.write(key: _recordingKey, value: file.path);
    setState(() {
      _recording = file;
      _recordingQuality = 'Harici, oynatılabilir MP4';
      _workflow.transition(FinalWorkflowState.recording);
    });
    _setStatus('MP4 seçildi: ${_fileName(path)}');
  });

  Future<void> _shareRecording() => _guarded(
    'Android paylaşım menüsü açılıyor',
    () async {
      if (!_authenticated || !_workflow.hasRecording) {
        throw StateError('Lifebox paylaşımı için doğrulanmış bir MP4 gerekir.');
      }
      final file = _recording;
      if (file == null || !await file.exists()) {
        throw StateError('Paylaşılacak MP4 bulunmuyor.');
      }
      final result = await SharePlus.instance.share(
        ShareParams(
          title: 'TEKNOFEST video kaydı',
          text: '5G Yol Güvenliği final video kaydı',
          files: [XFile(file.path, mimeType: 'video/mp4')],
        ),
      );
      setState(() {
        _shareMenuOpened = true;
      });
      _setStatus(
        result.status == ShareResultStatus.unavailable
            ? 'Android paylaşım menüsü açıldı; platform hedef uygulamayı raporlamıyor, Lifebox seçimini ekran kaydıyla doğrulayın.'
            : 'Android paylaşım menüsü tamamlandı; Lifebox seçimi cihaz ekran kaydıyla doğrulanmalıdır.',
      );
    },
  );

  Future<void> _uploadAndRun() => _guarded('Video VM’ye yükleniyor', () async {
    if (!_authenticated || !_workflow.hasRecording) {
      throw StateError('Upload için NV → QoD → recording sırası tamamlanmalıdır.');
    }
    final file = _recording;
    if (file == null || !await file.exists()) {
      throw StateError('Önce HLS kaydı oluşturun veya bir MP4 seçin.');
    }
    setState(() {
      _uploading = true;
      _workflow.transition(FinalWorkflowState.uploading);
    });
    try {
      final run = await _api.uploadVideo(file);
      final runId = run['runId'] as String;
      await _storage.write(key: _runKey, value: runId);
      setState(() {
        _run = run;
        _results = null;
        _workflow.transition(FinalWorkflowState.processing);
      });
      try {
        await _refreshTraceInternal();
      } on Object {
        // A trace refresh must not undo an already accepted HTTP 202 upload.
      }
      _startRunPolling(runId);
      _setStatus(
        'HTTP 202 + runId=$runId alındı; upload düğmesi yeniden kullanılabilir.',
      );
    } catch (_) {
      if (mounted) {
        setState(() => _workflow.restore(FinalWorkflowState.recording));
      }
      rethrow;
    } finally {
      if (mounted) setState(() => _uploading = false);
    }
  });

  Future<void> _refreshCurrentRun() =>
      _guarded('Aynı runId yenileniyor', () async {
        final runId = _currentRunId ?? await _storage.read(key: _runKey);
        if (runId == null || runId.isEmpty) {
          throw StateError('Yenilenecek runId bulunmuyor.');
        }
        await _updateRun(runId);
      });

  Future<void> _updateRun(String runId) async {
    final run = await _api.runStatus(runId);
    if (!mounted) return;
    setState(() => _run = run);
    if (run['status'] == 'DONE') {
      _runPoller?.cancel();
      final results = await _api.runResults(runId);
      if (!mounted) return;
      setState(() {
        _results = results;
        _workflow.restore(FinalWorkflowState.done);
      });
      _setStatus('runId=$runId analizi tamamlandı.');
    } else if (run['status'] == 'FAILED') {
      _runPoller?.cancel();
      setState(() {
        _workflow.restore(
          _recording == null
              ? FinalWorkflowState.qod
              : FinalWorkflowState.recording,
        );
      });
      _setStatus('Analiz başarısız: ${run['error'] ?? 'bilinmeyen hata'}');
    } else {
      setState(() => _workflow.restore(FinalWorkflowState.processing));
      _setStatus('Devam Ediyor... runId=$runId · ${run['status']}');
    }
  }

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
      await _updateRun(runId);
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
    _runPoller?.cancel();
    _api.sessionToken = null;
    await _storage.delete(key: _tokenKey);
    await _storage.delete(key: _runKey);
    await _player?.dispose();
    if (mounted) {
      setState(() {
        _session = null;
        _trace = null;
        _streamInfo = null;
        _hlsSelection = null;
        _streamStartedAt = null;
        _player = null;
        _run = null;
        _results = null;
        _qodAttempted = false;
        _qodSucceeded = false;
        _uploading = false;
        _shareMenuOpened = false;
        _workflow.reset();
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

  Duration _remainingUntil(DateTime deadlineAt) {
    final remaining = deadlineAt.difference(DateTime.now());
    if (remaining <= Duration.zero) {
      throw TimeoutException('300 saniyelik uçtan uca süre doldu.');
    }
    return remaining;
  }

  Map<String, dynamic>? get _qod {
    final value = _session?['qod'];
    return value is Map ? Map<String, dynamic>.from(value) : null;
  }

  bool get _networkStageReady => _qodAttempted && _workflow.qodAttempted;

  List<WorkflowStage> get _workflowStages {
    final failed = _run?['status'] == 'FAILED';
    const definitions = [
      (FinalWorkflowState.unverified, 'Doğrulanmadı'),
      (FinalWorkflowState.verified, 'Doğrulandı'),
      (FinalWorkflowState.qod, 'QoD'),
      (FinalWorkflowState.recording, 'Kayıt'),
      (FinalWorkflowState.uploading, 'Yükleniyor'),
      (FinalWorkflowState.processing, 'İşleniyor'),
      (FinalWorkflowState.done, 'Tamamlandı'),
    ];
    return [
      for (var index = 0; index < definitions.length; index++)
        WorkflowStage(
          number: index + 1,
          title: definitions[index].$2,
          caption: definitions[index].$1.code,
          state: failed &&
                  definitions[index].$1 == FinalWorkflowState.processing
              ? WorkflowStageState.failed
              : _workflow.state == FinalWorkflowState.done ||
                    definitions[index].$1.index < _workflow.state.index
              ? WorkflowStageState.complete
              : definitions[index].$1 == _workflow.state
              ? WorkflowStageState.active
              : WorkflowStageState.pending,
        ),
    ];
  }

  String get _environmentLabel => _backendReady ? 'VM HAZIR' : 'VM BEKLİYOR';

  String get _runStatusLabel => switch (_run?['status']) {
    'QUEUED' => 'SIRADA',
    'PROCESSING' => 'İŞLENİYOR',
    'DONE' => 'TAMAMLANDI',
    'FAILED' => 'BAŞARISIZ',
    _ => 'BEKLİYOR',
  };

  StatusTone get _runStatusTone => switch (_run?['status']) {
    'DONE' => StatusTone.success,
    'FAILED' => StatusTone.danger,
    'QUEUED' || 'PROCESSING' => StatusTone.primary,
    _ => StatusTone.neutral,
  };

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: SafeArea(
        child: AnimatedSwitcher(
          duration: const Duration(milliseconds: 240),
          switchInCurve: Curves.easeOutCubic,
          switchOutCurve: Curves.easeInCubic,
          child: switch (_selectedTab) {
            1 => _buildResultsPage(),
            2 => _buildTracePage(),
            _ => _buildFlowPage(),
          },
        ),
      ),
      bottomNavigationBar: Container(
        decoration: BoxDecoration(
          border: Border(top: BorderSide(color: finalLine(context))),
        ),
        child: NavigationBar(
          selectedIndex: _selectedTab,
          onDestinationSelected: (index) =>
              setState(() => _selectedTab = index),
          destinations: const [
            NavigationDestination(
              icon: Icon(Icons.route_outlined),
              selectedIcon: Icon(Icons.route_rounded),
              label: 'Akış',
            ),
            NavigationDestination(
              icon: Icon(Icons.analytics_outlined),
              selectedIcon: Icon(Icons.analytics_rounded),
              label: 'AI Sonucu',
            ),
            NavigationDestination(
              icon: Icon(Icons.hub_outlined),
              selectedIcon: Icon(Icons.hub_rounded),
              label: 'İzler',
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildFlowPage() {
    final player = _player;
    final qod = _qod;
    final qodReady = _qodSucceeded;
    return ListView(
      key: const ValueKey('flow-page'),
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 24),
      children: [
        FinalPageHeader(
          title: 'Final Demo',
          subtitle: '5G destekli video analizi ve yol güvenliği akışı',
          environmentLabel: _environmentLabel,
          onToggleTheme: widget.onToggleTheme,
        ),
        const SizedBox(height: 16),
        StatusBanner(status: _status, busy: _busy),
        const SizedBox(height: 14),
        WorkflowOverview(stages: _workflowStages),
        const SizedBox(height: 14),
        _buildVerificationCard(),
        const SizedBox(height: 14),
        OperationCard(
          kicker: '02 · Ağ kalitesi',
          title: 'Quality-on-Demand',
          icon: Icons.network_check_rounded,
          statusLabel: qodReady
              ? 'ETKİN'
              : _qodAttempted
              ? 'DÜŞÜK KALİTE'
              : 'HAZIR',
          statusTone: qodReady
              ? StatusTone.success
              : _qodAttempted
              ? StatusTone.warning
              : StatusTone.neutral,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              KeyValueGrid(
                items: [
                  KeyValueItem(
                    'QoS durumu',
                    '${qod?['qosStatus'] ?? (_qodAttempted ? 'FALLBACK' : 'Bekliyor')}',
                  ),
                  KeyValueItem(
                    'Süre',
                    qod?['duration'] == null ? '—' : '${qod?['duration']} sn',
                  ),
                  KeyValueItem(
                    'Profil',
                    '${qod?['qosProfile'] ?? 'teknofest2026'}',
                  ),
                  KeyValueItem('Oturum', '${qod?['sessionId'] ?? '—'}'),
                ],
              ),
              const SizedBox(height: 12),
              InfoLine(
                icon: Icons.shield_outlined,
                text:
                    _qodAttempted && !_qodSucceeded
                    ? 'QoD başarısız; NV oturumu korunuyor ve yalnız düşük kalite seçilecek.'
                    : 'Yüksek kalite için QoD başarısı ve gerçek throughput ölçümünün ikisi de zorunludur.',
              ),
              const SizedBox(height: 13),
              FilledButton.icon(
                onPressed:
                    !_authenticated ||
                        _busy ||
                        _workflow.state.index > FinalWorkflowState.qod.index
                    ? null
                    : _requestQod,
                icon: const Icon(Icons.bolt_rounded),
                label: Text(
                  qodReady ? 'QoD oturumunu yenile' : 'QoD oturumunu başlat',
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 14),
        OperationCard(
          kicker: '03 · Adaptif yayın',
          title: 'HLS kaydı ve MP4',
          icon: Icons.video_camera_front_outlined,
          statusLabel: _recording != null
              ? 'MP4 HAZIR'
              : player?.value.isInitialized == true
              ? 'YAYIN AÇIK'
              : 'BEKLİYOR',
          statusTone: _recording != null
              ? StatusTone.success
              : player?.value.isInitialized == true
              ? StatusTone.primary
              : StatusTone.neutral,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (player != null && player.value.isInitialized)
                ClipRRect(
                  borderRadius: BorderRadius.circular(16),
                  child: Stack(
                    children: [
                      AspectRatio(
                        aspectRatio: player.value.aspectRatio,
                        child: VideoPlayer(player),
                      ),
                      Positioned(
                        left: 10,
                        top: 10,
                        child: StatusPill(
                          label: 'TEKNOFEST HLS',
                          tone: StatusTone.danger,
                          compact: true,
                        ),
                      ),
                    ],
                  ),
                )
              else
                Container(
                  height: 178,
                  decoration: BoxDecoration(
                    color: const Color(0xFF0F172A),
                    borderRadius: BorderRadius.circular(16),
                  ),
                  child: const Column(
                    mainAxisAlignment: MainAxisAlignment.center,
                    children: [
                      Icon(
                        Icons.play_circle_outline_rounded,
                        color: Colors.white,
                        size: 42,
                      ),
                      SizedBox(height: 9),
                      Text(
                        'Adaptif yayın önizlemesi',
                        style: TextStyle(
                          color: Colors.white,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ],
                  ),
                ),
              if (player != null && player.value.isInitialized)
                VideoProgressIndicator(player, allowScrubbing: true),
              const SizedBox(height: 13),
              ActionWrap(
                children: [
                  FilledButton.icon(
                    onPressed: !_authenticated || !_qodAttempted || _busy
                        ? null
                        : _loadStream,
                    icon: const Icon(Icons.play_arrow_rounded),
                    label: Text(player == null ? 'HLS’yi aç' : 'Yayını yenile'),
                  ),
                  OutlinedButton.icon(
                    onPressed: !_authenticated || !_qodAttempted || _busy
                        ? null
                        : _recordStream,
                    icon: const Icon(Icons.fiber_manual_record_rounded),
                    label: const Text('MP4 kaydet'),
                  ),
                  OutlinedButton.icon(
                    onPressed: !_authenticated || !_qodAttempted || _busy
                        ? null
                        : _pickMp4,
                    icon: const Icon(Icons.video_file_outlined),
                    label: const Text('MP4 seç'),
                  ),
                ],
              ),
              if (_streamInfo != null) ...[
                const SizedBox(height: 12),
                InfoLine(
                  icon: Icons.network_cell_rounded,
                  text:
                      'QoD: ${_streamInfo?['qosStatus'] ?? 'etkin değil'} · Throughput: ${_hlsSelection?.throughputLabel ?? 'ölçüm bekleniyor'} · Seçim: ${_hlsSelection?.variant.resolution ?? 'bekleniyor'}',
                ),
              ],
              const SizedBox(height: 9),
              const InfoLine(
                icon: Icons.timer_outlined,
                text:
                    'Stream başlangıcından oynatılabilir MP4’e kadar mutlak süre 300 sn; hedef kayıt 113,92 sn.',
              ),
              if (_recording != null) ...[
                const SizedBox(height: 12),
                Container(
                  padding: const EdgeInsets.all(13),
                  decoration: BoxDecoration(
                    color: const Color(0xFFEBFBF3),
                    borderRadius: BorderRadius.circular(14),
                    border: Border.all(
                      color: FinalPalette.success.withValues(alpha: 0.2),
                    ),
                  ),
                  child: Row(
                    children: [
                      const Icon(
                        Icons.video_file_rounded,
                        color: FinalPalette.success,
                      ),
                      const SizedBox(width: 10),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              _fileName(_recording!.path),
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(
                                fontSize: 12,
                                fontWeight: FontWeight.w800,
                              ),
                            ),
                            Text(
                              [
                                _fileSizeLabel(_recording!),
                                if (_recordingQuality != null)
                                  _recordingQuality!,
                              ].join(' · '),
                              style: Theme.of(context).textTheme.labelSmall,
                            ),
                          ],
                        ),
                      ),
                      IconButton(
                        tooltip: 'Android paylaşım menüsü → Lifebox',
                        onPressed: !_authenticated || _busy
                            ? null
                            : _shareRecording,
                        icon: Icon(
                          _shareMenuOpened
                              ? Icons.task_alt_rounded
                              : Icons.ios_share_rounded,
                          size: 20,
                          color: _shareMenuOpened
                              ? FinalPalette.success
                              : null,
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ],
          ),
        ),
        const SizedBox(height: 14),
        OperationCard(
          kicker: '04–05 · Backend ve AI',
          title: 'Yükle ve inference başlat',
          icon: Icons.memory_rounded,
          statusLabel: _runStatusLabel,
          statusTone: _runStatusTone,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 14,
                ),
                decoration: BoxDecoration(
                  color: finalSurfaceSoft(context),
                  borderRadius: BorderRadius.circular(15),
                  border: Border.all(color: finalLine(context)),
                ),
                child: Row(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    const Icon(Icons.smartphone_rounded, size: 20),
                    _routeConnector(context),
                    const Icon(Icons.dns_outlined, size: 20),
                    _routeConnector(context),
                    const Icon(Icons.memory_rounded, size: 20),
                    _routeConnector(context),
                    const Icon(Icons.data_object_rounded, size: 20),
                  ],
                ),
              ),
              if (_run != null) ...[
                const SizedBox(height: 13),
                LinearProgressIndicator(value: _runActive ? null : 1),
                const SizedBox(height: 9),
                InfoLine(
                  icon: _run?['status'] == 'DONE'
                      ? Icons.task_alt_rounded
                      : _run?['status'] == 'FAILED'
                      ? Icons.error_outline_rounded
                      : Icons.hourglass_top_rounded,
                  tone: _runStatusTone,
                  text:
                      'Çalışma ${_run?['runId'] ?? '—'} · ${_run?['status'] ?? '—'}',
                ),
              ],
              const SizedBox(height: 13),
              ActionWrap(
                children: [
                  FilledButton.icon(
                    onPressed:
                        !_authenticated ||
                            !_workflow.hasRecording ||
                            _recording == null ||
                            _busy ||
                            _uploading
                        ? null
                        : _uploadAndRun,
                    icon: const Icon(Icons.cloud_upload_outlined),
                    label: Text(
                      _uploading ? 'Yükleniyor...' : 'Yükle ve analiz et',
                    ),
                  ),
                  OutlinedButton.icon(
                    onPressed:
                        !_authenticated || _currentRunId == null || _busy
                        ? null
                        : _refreshCurrentRun,
                    icon: const Icon(Icons.refresh_rounded),
                    label: const Text('Bu runId’yi yenile'),
                  ),
                ],
              ),
              if (_results != null) ...[
                const SizedBox(height: 10),
                FilledButton.tonalIcon(
                  onPressed: () => setState(() => _selectedTab = 1),
                  icon: const Icon(Icons.analytics_outlined),
                  label: const Text('AI sonucunu aç'),
                ),
              ],
            ],
          ),
        ),
      ],
    );
  }

  Widget _buildVerificationCard() {
    if (_authenticated) {
      return OperationCard(
        kicker: '01 · Open Gateway',
        title: 'Number Verification',
        icon: Icons.verified_user_rounded,
        statusLabel: 'DOĞRULANDI',
        statusTone: StatusTone.success,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            KeyValueGrid(
              items: [
                KeyValueItem('Telefon', '${_session?['phoneNumber'] ?? '—'}'),
                KeyValueItem('Doğrulama', 'devicePhoneNumberVerified: true'),
                KeyValueItem('Flow ID', '${_session?['flowId'] ?? '—'}'),
                KeyValueItem(
                  'Correlation ID',
                  '${_session?['correlationId'] ?? '—'}',
                ),
              ],
            ),
            const SizedBox(height: 12),
            ActionWrap(
              children: [
                OutlinedButton.icon(
                  onPressed: _busy ? null : _checkBackend,
                  icon: const Icon(Icons.dns_outlined),
                  label: const Text('VM’yi denetle'),
                ),
                OutlinedButton.icon(
                  onPressed: _busy ? null : _startVerification,
                  icon: const Icon(Icons.restart_alt_rounded),
                  label: const Text('Yeniden doğrula'),
                ),
              ],
            ),
            _backendSettings(),
          ],
        ),
      );
    }

    final darkTheme = buildFinalTheme(Brightness.dark);
    return Container(
      key: const ValueKey('verification-gate'),
      padding: const EdgeInsets.all(20),
      decoration: BoxDecoration(
        gradient: const LinearGradient(
          colors: [Color(0xFF111F35), Color(0xFF07101D)],
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
        ),
        borderRadius: BorderRadius.circular(24),
        border: Border.all(color: const Color(0xFF29415F)),
        boxShadow: const [
          BoxShadow(
            color: Color(0x260F172A),
            blurRadius: 30,
            offset: Offset(0, 14),
          ),
        ],
      ),
      child: Theme(
        data: darkTheme,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Container(
                  width: 46,
                  height: 46,
                  decoration: BoxDecoration(
                    color: FinalPalette.primary.withValues(alpha: 0.16),
                    borderRadius: BorderRadius.circular(15),
                    border: Border.all(
                      color: FinalPalette.primary.withValues(alpha: 0.28),
                    ),
                  ),
                  child: const Icon(
                    Icons.shield_outlined,
                    color: Color(0xFF93C5FD),
                  ),
                ),
                const Spacer(),
                const StatusPill(
                  label: 'OPEN GATEWAY',
                  tone: StatusTone.primary,
                ),
              ],
            ),
            const SizedBox(height: 20),
            const Text(
              '01 · NUMBER VERIFICATION',
              style: TextStyle(
                color: Color(0xFF93C5FD),
                fontSize: 10,
                fontWeight: FontWeight.w900,
                letterSpacing: 1.2,
              ),
            ),
            const SizedBox(height: 7),
            const Text(
              'Hattını doğrula',
              style: TextStyle(
                color: Colors.white,
                fontSize: 26,
                fontWeight: FontWeight.w800,
                letterSpacing: -0.6,
              ),
            ),
            const SizedBox(height: 7),
            Text(
              'SMS veya OTP gerekmeden cihazın hücresel bağlantısı üzerinden güvenli doğrulama başlatılır.',
              style: TextStyle(
                color: Colors.white.withValues(alpha: 0.66),
                fontSize: 12,
                height: 1.45,
              ),
            ),
            const SizedBox(height: 18),
            TextField(
              key: const ValueKey('phone-field'),
              controller: _phoneController,
              keyboardType: TextInputType.phone,
              decoration: const InputDecoration(
                labelText: 'Telefon numarası',
                hintText: '+905551112233',
                prefixIcon: Icon(Icons.phone_iphone_rounded),
              ),
            ),
            const SizedBox(height: 12),
            FilledButton.icon(
              onPressed: _busy ? null : _startVerification,
              icon: const Icon(Icons.verified_user_outlined),
              label: const Text('Numaramı doğrula'),
            ),
            const SizedBox(height: 8),
            OutlinedButton.icon(
              onPressed: _busy ? null : _checkBackend,
              icon: const Icon(Icons.dns_outlined),
              label: const Text('VM bağlantısını denetle'),
            ),
            _backendSettings(),
            const SizedBox(height: 4),
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Icon(
                  Icons.lock_outline_rounded,
                  size: 15,
                  color: Colors.white54,
                ),
                SizedBox(width: 7),
                Expanded(
                  child: Text(
                    'Open Gateway kimlik bilgileri yalnızca backend üzerinde tutulur.',
                    style: TextStyle(
                      color: Colors.white54,
                      fontSize: 10,
                      height: 1.4,
                    ),
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget _backendSettings() {
    return ExpansionTile(
      title: const Text('Bağlantı ayarları'),
      subtitle: const Text('VM backend adresi'),
      children: [
        TextField(
          key: const ValueKey('backend-field'),
          controller: _backendController,
          keyboardType: TextInputType.url,
          decoration: const InputDecoration(
            labelText: 'Backend adresi',
            hintText: 'http://sunucu-adresi',
            prefixIcon: Icon(Icons.dns_outlined),
          ),
        ),
        const SizedBox(height: 8),
      ],
    );
  }

  Widget _buildResultsPage() {
    return ListView(
      key: const ValueKey('results-page'),
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 24),
      children: [
        FinalPageHeader(
          title: 'AI Sonucu',
          subtitle: 'Resmî results.json çıktısı ve zaman çizelgesi',
          environmentLabel: _environmentLabel,
          onToggleTheme: widget.onToggleTheme,
        ),
        const SizedBox(height: 16),
        StatusBanner(status: _status, busy: _busy),
        const SizedBox(height: 14),
        if (_results != null)
          ResultsPanel(results: _results!)
        else if (_runActive)
          OperationCard(
            kicker: '05 · AI hattı',
            title: 'Devam Ediyor...',
            icon: Icons.memory_rounded,
            statusLabel: _runStatusLabel,
            statusTone: StatusTone.primary,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                const LinearProgressIndicator(),
                const SizedBox(height: 12),
                InfoLine(
                  icon: Icons.hourglass_top_rounded,
                  text:
                      'Çalışma ${_run?['runId'] ?? '—'} tamamlandığında sonuç otomatik yüklenecek.',
                ),
                const SizedBox(height: 10),
                OutlinedButton.icon(
                  onPressed: _busy ? null : _refreshCurrentRun,
                  icon: const Icon(Icons.refresh_rounded),
                  label: const Text('Bu runId’yi yenile'),
                ),
              ],
            ),
          )
        else if (_run?['status'] == 'FAILED')
          EmptyState(
            icon: Icons.error_outline_rounded,
            title: 'Analiz tamamlanamadı',
            message: '${_run?['error'] ?? 'Backend çalışma hatası bildirdi.'}',
            action: OutlinedButton.icon(
              onPressed: _busy ? null : _refreshCurrentRun,
              icon: const Icon(Icons.refresh_rounded),
              label: const Text('Bu runId’yi yenile'),
            ),
          )
        else
          EmptyState(
            icon: Icons.analytics_outlined,
            title: 'Henüz AI sonucu yok',
            message:
                'Akış ekranından bir MP4 yükleyin. Uygulama yalnız bu yüklemeden dönen runId’yi takip eder.',
            action: FilledButton.icon(
              onPressed: () => setState(() => _selectedTab = 0),
              icon: const Icon(Icons.route_rounded),
              label: const Text('Akışa dön'),
            ),
          ),
        if (_results != null) ...[
          const SizedBox(height: 12),
          OutlinedButton.icon(
            onPressed:
                !_authenticated || _currentRunId == null || _busy
                ? null
                : _refreshCurrentRun,
            icon: const Icon(Icons.refresh_rounded),
            label: const Text('Bu runId sonucunu yenile'),
          ),
        ],
      ],
    );
  }

  Widget _buildTracePage() {
    final qod = _qod;
    return ListView(
      key: const ValueKey('trace-page'),
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 24),
      children: [
        FinalPageHeader(
          title: 'İzler',
          subtitle: 'Oturum kimlikleri, bağlantı kayıtları ve hazırlık durumu',
          environmentLabel: _environmentLabel,
          onToggleTheme: widget.onToggleTheme,
        ),
        const SizedBox(height: 16),
        StatusBanner(status: _status, busy: _busy),
        const SizedBox(height: 14),
        OperationCard(
          kicker: 'Oturum bağlamı',
          title: 'Korelasyon kimlikleri',
          icon: Icons.tag_rounded,
          statusLabel: _authenticated ? 'AKTİF' : 'KAPALI',
          statusTone: _authenticated ? StatusTone.success : StatusTone.neutral,
          child: KeyValueGrid(
            items: [
              KeyValueItem('Flow ID', '${_session?['flowId'] ?? '—'}'),
              KeyValueItem(
                'Correlation ID',
                '${_session?['correlationId'] ?? '—'}',
              ),
              KeyValueItem('QoD Session ID', '${qod?['sessionId'] ?? '—'}'),
              KeyValueItem('Run ID', '${_run?['runId'] ?? '—'}'),
              KeyValueItem('Backend', _api.baseUrl),
              KeyValueItem('Akış durumu', _workflow.state.code),
              KeyValueItem('Çalışma durumu', '${_run?['status'] ?? '—'}'),
            ],
          ),
        ),
        const SizedBox(height: 14),
        ReadinessPanel(
          checks: [
            ReadinessCheck(
              label: 'VM backend erişimi',
              ready: _health?['backendReachable'] == true,
            ),
            ReadinessCheck(
              label: 'Canlı Open Gateway erişimi',
              ready: _health?['gatewayReady'] == true,
            ),
            ReadinessCheck(
              label: 'Number Verification oturumu',
              ready: _authenticated,
            ),
            ReadinessCheck(
              label: 'QoD veya güvenli yayın stratejisi',
              ready: _networkStageReady,
            ),
            ReadinessCheck(
              label: 'Gerçek HLS throughput ölçümü',
              ready: (_hlsSelection?.measuredThroughputBps ?? 0) > 0,
            ),
            ReadinessCheck(
              label: 'MP4 kayıt dosyası',
              ready: _recording != null,
            ),
            ReadinessCheck(
              label: 'Android paylaşım menüsü açıldı',
              ready: _shareMenuOpened,
            ),
            ReadinessCheck(label: 'AI çalışma kaydı', ready: _run != null),
            ReadinessCheck(
              label: 'Resmî results.json sonucu',
              ready: _results != null,
            ),
          ],
        ),
        const SizedBox(height: 14),
        if (_trace != null)
          TracePanel(trace: _trace!)
        else
          const EmptyState(
            icon: Icons.hub_outlined,
            title: 'Bağlantı kaydı bekleniyor',
            message:
                'Numara doğrulandıktan sonra Open Gateway ve backend olayları bu ekranda görüntülenir.',
          ),
        const SizedBox(height: 14),
        ActionWrap(
          children: [
            FilledButton.icon(
              onPressed: !_authenticated || _busy ? null : _refreshTrace,
              icon: const Icon(Icons.refresh_rounded),
              label: const Text('İzleri yenile'),
            ),
            OutlinedButton.icon(
              onPressed: _busy ? null : _checkBackend,
              icon: const Icon(Icons.dns_outlined),
              label: const Text('VM’yi denetle'),
            ),
            if (_authenticated)
              OutlinedButton.icon(
                onPressed: _busy ? null : _logout,
                icon: const Icon(Icons.logout_rounded),
                label: const Text('Oturumu kapat'),
              ),
          ],
        ),
      ],
    );
  }

  Widget _routeConnector(BuildContext context) {
    return Expanded(
      child: Container(
        height: 1,
        margin: const EdgeInsets.symmetric(horizontal: 7),
        color: finalLine(context),
      ),
    );
  }

  String _fileSizeLabel(File file) {
    try {
      final bytes = file.lengthSync();
      if (bytes >= 1024 * 1024) {
        return '${(bytes / (1024 * 1024)).toStringAsFixed(1)} MB';
      }
      return '${(bytes / 1024).toStringAsFixed(1)} KB';
    } on FileSystemException {
      return 'Dosya hazır';
    }
  }
}

String _fileName(String path) => path.split(Platform.pathSeparator).last;
