import 'package:flutter/material.dart';

/// Colour names used by the study screens (from Lithira's App-Study theme.dart),
/// taken from the app's Material colours so they work in light and dark mode.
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
