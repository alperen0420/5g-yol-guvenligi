import 'package:flutter_test/flutter_test.dart';
import 'package:yol_guvenligi_final/workflow_state.dart';

void main() {
  test('final workflow follows the required seven-state order', () {
    final machine = FinalWorkflowMachine();

    expect(machine.state, FinalWorkflowState.unverified);
    for (final state in const [
      FinalWorkflowState.verified,
      FinalWorkflowState.qod,
      FinalWorkflowState.recording,
      FinalWorkflowState.uploading,
      FinalWorkflowState.processing,
      FinalWorkflowState.done,
    ]) {
      machine.transition(state);
      expect(machine.state, state);
    }
  });

  test('NV and QoD gates cannot be skipped', () {
    final machine = FinalWorkflowMachine();

    expect(
      () => machine.transition(FinalWorkflowState.recording),
      throwsStateError,
    );
    machine.transition(FinalWorkflowState.verified);
    expect(
      () => machine.transition(FinalWorkflowState.uploading),
      throwsStateError,
    );
  });

  test('QoD fallback preserves verified state but does not unlock high quality', () {
    final machine = FinalWorkflowMachine();

    machine.transition(FinalWorkflowState.verified);
    machine.transition(FinalWorkflowState.qod);

    expect(machine.isVerified, isTrue);
    expect(machine.qodAttempted, isTrue);
    expect(
      isSuccessfulQod({
        'qosStatus': 'FAILED',
        'providerHttpStatus': 503,
        'duration': 300,
      }),
      isFalse,
    );
  });

  test('a new upload is allowed after 202 while processing', () {
    final machine = FinalWorkflowMachine(
      initialState: FinalWorkflowState.processing,
    );

    machine.transition(FinalWorkflowState.uploading);
    machine.transition(FinalWorkflowState.processing);
    expect(machine.state, FinalWorkflowState.processing);
  });

  test('E.164 input is normalized and invalid input is rejected', () {
    expect(normalizeE164(' +90 (555) 111-22-33 '), '+905551112233');
    expect(() => normalizeE164('0555 111 22 33'), throwsFormatException);
  });

  test('QoD success requires normalized provider proof and 300 seconds', () {
    expect(
      isSuccessfulQod({
        'qosStatus': 'REQUESTED',
        'providerHttpStatus': 201,
        'duration': 300,
      }),
      isTrue,
    );
    expect(
      isSuccessfulQod({
        'qosStatus': 'REQUESTED',
        'providerHttpStatus': 201,
        'duration': 60,
      }),
      isFalse,
    );
  });
}
