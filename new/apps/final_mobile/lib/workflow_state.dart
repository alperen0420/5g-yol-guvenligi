enum FinalWorkflowState {
  unverified,
  verified,
  qod,
  recording,
  uploading,
  processing,
  done,
}

extension FinalWorkflowStateLabel on FinalWorkflowState {
  String get label => switch (this) {
    FinalWorkflowState.unverified => 'Doğrulanmadı',
    FinalWorkflowState.verified => 'Doğrulandı',
    FinalWorkflowState.qod => 'QoD',
    FinalWorkflowState.recording => 'Kayıt',
    FinalWorkflowState.uploading => 'Yükleniyor',
    FinalWorkflowState.processing => 'İşleniyor',
    FinalWorkflowState.done => 'Tamamlandı',
  };

  String get code => switch (this) {
    FinalWorkflowState.unverified => 'unverified',
    FinalWorkflowState.verified => 'verified',
    FinalWorkflowState.qod => 'qod',
    FinalWorkflowState.recording => 'recording',
    FinalWorkflowState.uploading => 'uploading',
    FinalWorkflowState.processing => 'processing',
    FinalWorkflowState.done => 'done',
  };
}

class FinalWorkflowMachine {
  FinalWorkflowMachine({
    FinalWorkflowState initialState = FinalWorkflowState.unverified,
  }) : _state = initialState;

  FinalWorkflowState _state;

  FinalWorkflowState get state => _state;

  bool get isVerified => _state.index >= FinalWorkflowState.verified.index;

  bool get qodAttempted => _state.index >= FinalWorkflowState.qod.index;

  bool get hasRecording =>
      _state.index >= FinalWorkflowState.recording.index;

  bool canTransition(FinalWorkflowState next) {
    if (next == _state) return true;
    return _allowedTransitions[_state]!.contains(next);
  }

  void transition(FinalWorkflowState next) {
    if (!canTransition(next)) {
      throw StateError(
        'Geçersiz final akışı geçişi: ${_state.code} → ${next.code}',
      );
    }
    _state = next;
  }

  void restore(FinalWorkflowState state) {
    _state = state;
  }

  void reset() {
    _state = FinalWorkflowState.unverified;
  }
}

const _allowedTransitions = <FinalWorkflowState, Set<FinalWorkflowState>>{
  FinalWorkflowState.unverified: {FinalWorkflowState.verified},
  FinalWorkflowState.verified: {
    FinalWorkflowState.unverified,
    FinalWorkflowState.qod,
  },
  FinalWorkflowState.qod: {
    FinalWorkflowState.unverified,
    FinalWorkflowState.verified,
    FinalWorkflowState.recording,
  },
  FinalWorkflowState.recording: {
    FinalWorkflowState.unverified,
    FinalWorkflowState.qod,
    FinalWorkflowState.uploading,
  },
  FinalWorkflowState.uploading: {
    FinalWorkflowState.unverified,
    FinalWorkflowState.recording,
    FinalWorkflowState.processing,
  },
  FinalWorkflowState.processing: {
    FinalWorkflowState.unverified,
    FinalWorkflowState.recording,
    FinalWorkflowState.uploading,
    FinalWorkflowState.done,
  },
  FinalWorkflowState.done: {
    FinalWorkflowState.unverified,
    FinalWorkflowState.recording,
    FinalWorkflowState.uploading,
    FinalWorkflowState.processing,
  },
};

final _e164Pattern = RegExp(r'^\+[1-9][0-9]{4,14}$');

String normalizeE164(String input) {
  final normalized = input.trim().replaceAll(RegExp(r'[\s()\-]'), '');
  if (!_e164Pattern.hasMatch(normalized)) {
    throw const FormatException(
      'Telefon numarası +905551112233 biçiminde E.164 olmalıdır.',
    );
  }
  return normalized;
}

bool isSuccessfulQod(Map<String, dynamic>? response) {
  if (response == null) return false;
  final status = response['qosStatus']?.toString().toUpperCase();
  final providerStatus = response['providerHttpStatus'];
  final duration = response['duration'];
  return const {'REQUESTED', 'AVAILABLE'}.contains(status) &&
      providerStatus == 201 &&
      duration == 300;
}
