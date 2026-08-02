import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:yol_guvenligi_final/main.dart';

void main() {
  testWidgets('final workflow sections are visible', (tester) async {
    await tester.pumpWidget(const FinalApp(enablePlatformServices: false));

    expect(find.text('5G & Yapay Zekâ Yol Güvenliği'), findsOneWidget);
    expect(find.text('VM ve Number Verification'), findsOneWidget);
    expect(find.text('QoD ve HLS akışı'), findsOneWidget);
    expect(find.text('MP4 kayıt ve paylaşım'), findsOneWidget);

    await tester.drag(find.byType(ListView), const Offset(0, -700));
    await tester.pumpAndSettle();
    expect(find.text('Yapay zekâ analizi'), findsOneWidget);
  });
}
