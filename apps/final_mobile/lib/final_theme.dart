import 'package:flutter/material.dart';

abstract final class FinalPalette {
  static const primary = Color(0xFF1967FF);
  static const primaryStrong = Color(0xFF0F4FD1);
  static const success = Color(0xFF0F9F6F);
  static const warning = Color(0xFFD98B08);
  static const danger = Color(0xFFE5484D);

  static const lightBackground = Color(0xFFF4F7FB);
  static const lightSurface = Color(0xFFFFFFFF);
  static const lightSurfaceSoft = Color(0xFFF5F8FC);
  static const lightLine = Color(0xFFD7E2EF);
  static const lightText = Color(0xFF0F172A);
  static const lightMuted = Color(0xFF64748B);

  static const darkBackground = Color(0xFF09111D);
  static const darkSurface = Color(0xFF111D2D);
  static const darkSurfaceSoft = Color(0xFF172538);
  static const darkLine = Color(0xFF2B3E56);
  static const darkText = Color(0xFFF4F7FB);
  static const darkMuted = Color(0xFF9AAAC0);
}

ThemeData buildFinalTheme(Brightness brightness) {
  final dark = brightness == Brightness.dark;
  final background = dark
      ? FinalPalette.darkBackground
      : FinalPalette.lightBackground;
  final surface = dark ? FinalPalette.darkSurface : FinalPalette.lightSurface;
  final surfaceSoft = dark
      ? FinalPalette.darkSurfaceSoft
      : FinalPalette.lightSurfaceSoft;
  final line = dark ? FinalPalette.darkLine : FinalPalette.lightLine;
  final text = dark ? FinalPalette.darkText : FinalPalette.lightText;
  final muted = dark ? FinalPalette.darkMuted : FinalPalette.lightMuted;

  final scheme = ColorScheme.fromSeed(
    seedColor: FinalPalette.primary,
    brightness: brightness,
    primary: FinalPalette.primary,
    surface: surface,
    error: FinalPalette.danger,
  );

  final base = ThemeData(
    brightness: brightness,
    colorScheme: scheme,
    scaffoldBackgroundColor: background,
    useMaterial3: true,
  );

  return base.copyWith(
    textTheme: base.textTheme.copyWith(
      headlineSmall: base.textTheme.headlineSmall?.copyWith(
        color: text,
        fontSize: 28,
        fontWeight: FontWeight.w800,
        letterSpacing: -0.8,
        height: 1.08,
      ),
      titleLarge: base.textTheme.titleLarge?.copyWith(
        color: text,
        fontSize: 19,
        fontWeight: FontWeight.w800,
        letterSpacing: -0.3,
      ),
      titleMedium: base.textTheme.titleMedium?.copyWith(
        color: text,
        fontSize: 16,
        fontWeight: FontWeight.w700,
      ),
      bodyMedium: base.textTheme.bodyMedium?.copyWith(
        color: text,
        height: 1.42,
      ),
      bodySmall: base.textTheme.bodySmall?.copyWith(color: muted, height: 1.4),
      labelLarge: base.textTheme.labelLarge?.copyWith(
        fontWeight: FontWeight.w700,
      ),
      labelSmall: base.textTheme.labelSmall?.copyWith(
        color: muted,
        fontWeight: FontWeight.w600,
      ),
    ),
    appBarTheme: AppBarTheme(
      elevation: 0,
      scrolledUnderElevation: 0,
      backgroundColor: background,
      foregroundColor: text,
    ),
    cardTheme: CardThemeData(
      color: surface,
      surfaceTintColor: Colors.transparent,
      elevation: 0,
      margin: EdgeInsets.zero,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(22),
        side: BorderSide(color: line),
      ),
    ),
    dividerTheme: DividerThemeData(color: line, thickness: 1),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: surfaceSoft,
      labelStyle: TextStyle(color: muted),
      hintStyle: TextStyle(color: muted.withValues(alpha: 0.8)),
      contentPadding: const EdgeInsets.symmetric(horizontal: 15, vertical: 14),
      enabledBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(14),
        borderSide: BorderSide(color: line),
      ),
      focusedBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(14),
        borderSide: const BorderSide(color: FinalPalette.primary, width: 1.5),
      ),
      disabledBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(14),
        borderSide: BorderSide(color: line.withValues(alpha: 0.7)),
      ),
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        minimumSize: const Size(0, 48),
        padding: const EdgeInsets.symmetric(horizontal: 17, vertical: 13),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
        textStyle: const TextStyle(fontWeight: FontWeight.w700),
      ),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        minimumSize: const Size(0, 48),
        padding: const EdgeInsets.symmetric(horizontal: 17, vertical: 13),
        side: BorderSide(color: line),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
        textStyle: const TextStyle(fontWeight: FontWeight.w700),
      ),
    ),
    iconButtonTheme: IconButtonThemeData(
      style: IconButton.styleFrom(
        backgroundColor: surfaceSoft,
        foregroundColor: text,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(13)),
      ),
    ),
    navigationBarTheme: NavigationBarThemeData(
      height: 76,
      elevation: 0,
      backgroundColor: surface,
      indicatorColor: const Color(0xFFE8F0FF),
      labelTextStyle: WidgetStateProperty.resolveWith(
        (states) => TextStyle(
          color: states.contains(WidgetState.selected)
              ? FinalPalette.primaryStrong
              : muted,
          fontSize: 12,
          fontWeight: states.contains(WidgetState.selected)
              ? FontWeight.w800
              : FontWeight.w600,
        ),
      ),
      iconTheme: WidgetStateProperty.resolveWith(
        (states) => IconThemeData(
          color: states.contains(WidgetState.selected)
              ? FinalPalette.primaryStrong
              : muted,
        ),
      ),
    ),
    expansionTileTheme: ExpansionTileThemeData(
      iconColor: FinalPalette.primary,
      collapsedIconColor: muted,
      shape: const Border(),
      collapsedShape: const Border(),
      tilePadding: EdgeInsets.zero,
      childrenPadding: EdgeInsets.zero,
    ),
    chipTheme: base.chipTheme.copyWith(
      backgroundColor: surfaceSoft,
      selectedColor: const Color(0xFFE8F0FF),
      side: BorderSide(color: line),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
      labelStyle: TextStyle(color: text, fontWeight: FontWeight.w600),
    ),
  );
}

Color finalSurfaceSoft(BuildContext context) =>
    Theme.of(context).brightness == Brightness.dark
    ? FinalPalette.darkSurfaceSoft
    : FinalPalette.lightSurfaceSoft;

Color finalLine(BuildContext context) =>
    Theme.of(context).brightness == Brightness.dark
    ? FinalPalette.darkLine
    : FinalPalette.lightLine;

Color finalMuted(BuildContext context) =>
    Theme.of(context).brightness == Brightness.dark
    ? FinalPalette.darkMuted
    : FinalPalette.lightMuted;
