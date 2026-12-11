/// Post-processing of the board's per-frame bowel-sound probabilities,
/// the same as the training project's BS-SED-UNet inference.py, so the app
/// counts events the way the reported test metrics do:
///
///   1. smooth_scores       median filter of `kernel` frames, edges extended
///                          (scipy median_filter mode="nearest")
///   2. binarize            frame >= `frame`; with hysteresis (`low` set), a
///                          run of frames >= low is an event only if one of
///                          its frames reaches `frame`
///   3. _smooth_binary_runs bridge gaps of <= `maxGap` frames, then drop runs
///                          shorter than `minRun` frames
///   4. events_from_labels  [start, end) of each remaining positive run
///
/// The tuned values come from models_floor_1s/thresholds_ptq.json (the int8
/// 1 s model that runs on the board): copy them into [kTunedPostProcess].
library;
class PostProcessParams {
  final double frame; // high threshold, 0..1
  final double? low; // hysteresis low threshold, or null
  final int kernel; // median filter length in frames (1 = off)
  final int minRun; // shortest event kept, frames
  final int maxGap; // longest gap bridged, frames

  const PostProcessParams({
    required this.frame,
    this.low,
    required this.kernel,
    required this.minRun,
    required this.maxGap,
  });

  /// From a thresholds.json map ({"frame":..,"low":..,"kernel":..,"min_run":..,"max_gap":..}).
  factory PostProcessParams.fromJson(Map<String, dynamic> j) => PostProcessParams(
        frame: (j['frame'] as num).toDouble(),
        low: j['low'] == null ? null : (j['low'] as num).toDouble(),
        kernel: (j['kernel'] as num).toInt(),
        minRun: (j['min_run'] as num).toInt(),
        maxGap: (j['max_gap'] as num).toInt(),
      );
}

/// >>> Paste the values of models_floor_1s/thresholds_ptq.json here. <<<
/// Until then these reproduce the old behaviour (plain 0.5 per frame).
const PostProcessParams kTunedPostProcess = PostProcessParams(
  frame: 0.5,
  low: null,
  kernel: 1,
  minRun: 1,
  maxGap: 0,
);

/// Median filter with edge extension (scipy.ndimage.median_filter,
/// mode="nearest"). For even kernels scipy centres at size ~/ 2 as well.
List<double> smoothScores(List<double> raw, int kernel) {
  if (kernel <= 1 || raw.isEmpty) return List<double>.from(raw);
  final n = raw.length;
  final half = kernel ~/ 2;
  final out = List<double>.filled(n, 0);
  final window = List<double>.filled(kernel, 0);
  for (var i = 0; i < n; i++) {
    for (var k = 0; k < kernel; k++) {
      var j = i + k - half;
      if (j < 0) j = 0;
      if (j > n - 1) j = n - 1;
      window[k] = raw[j];
    }
    window.sort();
    out[i] = window[kernel ~/ 2];
  }
  return out;
}

/// [start, end) of each run of true values.
List<List<int>> eventsFromLabels(List<bool> labels) {
  final events = <List<int>>[];
  int? start;
  for (var i = 0; i <= labels.length; i++) {
    final on = i < labels.length && labels[i];
    if (on && start == null) {
      start = i;
    } else if (!on && start != null) {
      events.add([start, i]);
      start = null;
    }
  }
  return events;
}

List<bool> binarize(List<double> scores, double high, double? low) {
  if (low == null) return [for (final s in scores) s >= high];
  final labels = List<bool>.filled(scores.length, false);
  for (final e in eventsFromLabels([for (final s in scores) s >= low])) {
    var peak = scores[e[0]];
    for (var i = e[0]; i < e[1]; i++) {
      if (scores[i] > peak) peak = scores[i];
    }
    if (peak >= high) {
      for (var i = e[0]; i < e[1]; i++) {
        labels[i] = true;
      }
    }
  }
  return labels;
}

/// Bridge gaps of <= maxGap frames, then remove runs shorter than minRun.
List<bool> smoothBinaryRuns(List<bool> input, int minRun, int maxGap) {
  final labels = List<bool>.from(input);
  if (maxGap > 0) {
    final positive = <int>[
      for (var i = 0; i < input.length; i++)
        if (input[i]) i
    ];
    for (var k = 0; k + 1 < positive.length; k++) {
      final left = positive[k], right = positive[k + 1];
      final gap = right - left - 1;
      if (gap > 0 && gap <= maxGap) {
        for (var i = left; i <= right; i++) {
          labels[i] = true;
        }
      }
    }
  }
  int? runStart;
  for (var i = 0; i <= labels.length; i++) {
    if (i < labels.length && labels[i] && runStart == null) {
      runStart = i;
    } else if ((i == labels.length || !labels[i]) && runStart != null) {
      if (i - runStart < minRun) {
        for (var j = runStart; j < i; j++) {
          labels[j] = false;
        }
      }
      runStart = null;
    }
  }
  return labels;
}

/// Smoothed scores and final frame labels (inference.postprocess).
({List<double> scores, List<bool> labels}) postprocess(
    List<double> raw, PostProcessParams p) {
  final scores = smoothScores(raw, p.kernel);
  final labels = smoothBinaryRuns(binarize(scores, p.frame, p.low), p.minRun, p.maxGap);
  return (scores: scores, labels: labels);
}