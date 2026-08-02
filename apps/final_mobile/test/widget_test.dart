import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:yol_guvenligi_final/final_theme.dart';
import 'package:yol_guvenligi_final/final_widgets.dart';
import 'package:yol_guvenligi_final/main.dart';

void main() {
  testWidgets('Trafik YZ final shell exposes the complete workflow', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    await tester.pumpWidget(const FinalApp(enablePlatformServices: false));

    expect(find.text('TRAFİK YZ'), findsOneWidget);
    expect(find.text('Final Demo'), findsOneWidget);
    expect(find.text('Uçtan uca işlem zinciri'), findsOneWidget);
    expect(find.text('Hattını doğrula'), findsOneWidget);
    expect(find.text('Akış'), findsOneWidget);
    expect(find.text('AI Sonucu'), findsOneWidget);
    expect(find.text('İzler'), findsOneWidget);

    await tester.drag(
      find.byKey(const ValueKey('flow-page')),
      const Offset(0, -760),
    );
    await tester.pumpAndSettle();
    expect(find.text('Quality-on-Demand'), findsOneWidget);

    await tester.tap(find.text('AI Sonucu'));
    await tester.pumpAndSettle();
    expect(find.text('Henüz AI sonucu yok'), findsOneWidget);

    await tester.tap(find.text('İzler'));
    await tester.pumpAndSettle();
    expect(find.text('Korelasyon kimlikleri'), findsOneWidget);
    await tester.drag(
      find.byKey(const ValueKey('trace-page')),
      const Offset(0, -560),
    );
    await tester.pumpAndSettle();
    expect(find.text('Final hazırlık kontrolü'), findsOneWidget);
  });

  testWidgets('official result fields and simultaneous detections are kept', (
    tester,
  ) async {
    final results = <String, dynamic>{
      'video_id': 'video.mp4',
      'arac_bilgisi': {
        'tip': 'suv',
        'plaka': '34TC8532',
        'renk': 'siyah',
        'confidence_score': 0.92,
      },
      'tespitler': [
        {
          'zaman_saniye': 92.58,
          'kategori': 'sofor_eylemi',
          'etiket': 'telefonla_konusma',
          'confidence_score': 0.84,
        },
        {
          'zaman_saniye': 92.58,
          'kategori': 'nesne',
          'etiket': 'bilgisayar',
          'confidence_score': 0.71,
        },
      ],
    };

    await tester.pumpWidget(
      MaterialApp(
        theme: buildFinalTheme(Brightness.light),
        home: Scaffold(
          body: SingleChildScrollView(child: ResultsPanel(results: results)),
        ),
      ),
    );

    expect(find.text('34TC8532'), findsOneWidget);
    expect(find.text('Tespitler (2)'), findsOneWidget);
    expect(find.text('Telefonla konusma'), findsOneWidget);
    expect(find.text('Bilgisayar'), findsOneWidget);
    expect(find.text('92.6 sn'), findsNWidgets(2));
  });
}
