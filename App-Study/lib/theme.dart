import 'package:flutter/material.dart';

/// App look, matching the OpenGUT Live app: Material 3 colors generated
/// from one teal-green seed, light or dark following the phone setting.
const Color kSeedColor = Color(0xFF2E7D6B);

ThemeData buildAppTheme(Brightness brightness) => ThemeData(
      colorSchemeSeed: kSeedColor,
      brightness: brightness,
      useMaterial3: true,
    );

/// Named colors for the app's screens, taken from the current theme so
/// they work in light and dark mode. Use as `context.mutedText` etc.
extension AppColors on BuildContext {
  ColorScheme get colors => Theme.of(this).colorScheme;

  /// Main text and icons.
  Color get textColor => colors.onSurface;

  /// Secondary text (descriptions, labels).
  Color get mutedText => colors.onSurfaceVariant;

  /// Least important text (hints, footnotes).
  Color get faintText => colors.onSurfaceVariant.withValues(alpha: 0.7);

  /// Background of the rounded info cards.
  Color get cardColor => colors.surfaceContainerHigh;

  /// Thin card outlines and dividers.
  Color get borderColor => colors.outlineVariant;

  /// Good / done / active.
  Color get okColor => colors.primary;

  /// Recording, and errors.
  Color get recordColor => colors.error;

  /// Live audio.
  Color get liveColor => colors.tertiary;

  /// Warnings that aren't errors.
  Color get warnColor => Theme.of(this).brightness == Brightness.dark
      ? const Color(0xFFFFB74D)
      : const Color(0xFFB26A00);
}
