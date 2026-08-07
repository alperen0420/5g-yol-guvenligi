import 'dart:convert';

import 'package:flutter/material.dart';

import 'final_theme.dart';

enum StatusTone { neutral, primary, success, warning, danger }

enum WorkflowStageState { complete, active, pending, failed }

class WorkflowStage {
  const WorkflowStage({
    required this.number,
    required this.title,
    required this.caption,
    required this.state,
  });

  final int number;
  final String title;
  final String caption;
  final WorkflowStageState state;
}

class FinalPageHeader extends StatelessWidget {
  const FinalPageHeader({
    super.key,
    required this.title,
    required this.subtitle,
    required this.environmentLabel,
    required this.onToggleTheme,
  });

  final String title;
  final String subtitle;
  final String environmentLabel;
  final VoidCallback onToggleTheme;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(2, 6, 2, 2),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Container(
                      width: 18,
                      height: 18,
                      decoration: BoxDecoration(
                        color: FinalPalette.primary,
                        borderRadius: BorderRadius.circular(6),
                      ),
                      child: const Icon(
                        Icons.route_outlined,
                        size: 12,
                        color: Colors.white,
                      ),
                    ),
                    const SizedBox(width: 7),
                    const Text(
                      'TRAFİK YZ',
                      style: TextStyle(
                        color: FinalPalette.primaryStrong,
                        fontSize: 11,
                        fontWeight: FontWeight.w900,
                        letterSpacing: 1.5,
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 7),
                Text(title, style: Theme.of(context).textTheme.headlineSmall),
                const SizedBox(height: 4),
                Text(subtitle, style: Theme.of(context).textTheme.bodySmall),
              ],
            ),
          ),
          const SizedBox(width: 10),
          Column(
            crossAxisAlignment: CrossAxisAlignment.end,
            children: [
              StatusPill(
                label: environmentLabel,
                tone: environmentLabel == 'VM HAZIR'
                    ? StatusTone.success
                    : StatusTone.neutral,
                compact: true,
              ),
              const SizedBox(height: 8),
              IconButton(
                tooltip: 'Tema değiştir',
                onPressed: onToggleTheme,
                icon: Icon(
                  Theme.of(context).brightness == Brightness.dark
                      ? Icons.light_mode_outlined
                      : Icons.dark_mode_outlined,
                  size: 20,
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

class SectionKicker extends StatelessWidget {
  const SectionKicker(this.text, {super.key});

  final String text;

  @override
  Widget build(BuildContext context) {
    return Text(
      text.toUpperCase(),
      style: const TextStyle(
        color: FinalPalette.primaryStrong,
        fontSize: 10,
        fontWeight: FontWeight.w900,
        letterSpacing: 1.15,
      ),
    );
  }
}

class StatusPill extends StatelessWidget {
  const StatusPill({
    super.key,
    required this.label,
    this.tone = StatusTone.neutral,
    this.compact = false,
  });

  final String label;
  final StatusTone tone;
  final bool compact;

  @override
  Widget build(BuildContext context) {
    final colors = _toneColors(context, tone);
    return Container(
      padding: EdgeInsets.symmetric(
        horizontal: compact ? 9 : 11,
        vertical: compact ? 6 : 7,
      ),
      decoration: BoxDecoration(
        color: colors.$2,
        borderRadius: BorderRadius.circular(999),
        border: Border.all(color: colors.$1.withValues(alpha: 0.22)),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Container(
            width: 6,
            height: 6,
            decoration: BoxDecoration(color: colors.$1, shape: BoxShape.circle),
          ),
          const SizedBox(width: 6),
          Text(
            label,
            style: TextStyle(
              color: colors.$1,
              fontSize: compact ? 9 : 10,
              fontWeight: FontWeight.w900,
              letterSpacing: 0.3,
            ),
          ),
        ],
      ),
    );
  }
}

class StatusBanner extends StatelessWidget {
  const StatusBanner({super.key, required this.status, required this.busy});

  final String status;
  final bool busy;

  @override
  Widget build(BuildContext context) {
    return AnimatedContainer(
      duration: const Duration(milliseconds: 220),
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 13),
      decoration: BoxDecoration(
        color: const Color(0xFFE8F0FF),
        borderRadius: BorderRadius.circular(15),
        border: Border.all(color: FinalPalette.primary.withValues(alpha: 0.2)),
      ),
      child: Row(
        children: [
          if (busy)
            const SizedBox(
              width: 18,
              height: 18,
              child: CircularProgressIndicator(strokeWidth: 2.2),
            )
          else
            const Icon(
              Icons.info_outline_rounded,
              size: 19,
              color: FinalPalette.primaryStrong,
            ),
          const SizedBox(width: 10),
          Expanded(
            child: Text(
              status,
              style: const TextStyle(
                color: FinalPalette.primaryStrong,
                fontSize: 12,
                fontWeight: FontWeight.w700,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class WorkflowOverview extends StatelessWidget {
  const WorkflowOverview({super.key, required this.stages});

  final List<WorkflowStage> stages;

  @override
  Widget build(BuildContext context) {
    final complete = stages
        .where((stage) => stage.state == WorkflowStageState.complete)
        .length;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      const SectionKicker('Canlı final akışı'),
                      const SizedBox(height: 5),
                      Text(
                        'Uçtan uca işlem zinciri',
                        style: Theme.of(context).textTheme.titleMedium,
                      ),
                    ],
                  ),
                ),
                StatusPill(
                  label: '$complete / ${stages.length}',
                  tone: complete == stages.length
                      ? StatusTone.success
                      : StatusTone.primary,
                ),
              ],
            ),
            const SizedBox(height: 14),
            LayoutBuilder(
              builder: (context, constraints) {
                const gap = 8.0;
                final itemWidth = (constraints.maxWidth - (gap * 2)) / 3;
                return Wrap(
                  spacing: gap,
                  runSpacing: gap,
                  children: [
                    for (final stage in stages)
                      SizedBox(
                        width: itemWidth,
                        child: _WorkflowStageTile(stage: stage),
                      ),
                  ],
                );
              },
            ),
          ],
        ),
      ),
    );
  }
}

class _WorkflowStageTile extends StatelessWidget {
  const _WorkflowStageTile({required this.stage});

  final WorkflowStage stage;

  @override
  Widget build(BuildContext context) {
    final tone = switch (stage.state) {
      WorkflowStageState.complete => StatusTone.success,
      WorkflowStageState.active => StatusTone.primary,
      WorkflowStageState.failed => StatusTone.danger,
      WorkflowStageState.pending => StatusTone.neutral,
    };
    final colors = _toneColors(context, tone);
    final active = stage.state == WorkflowStageState.active;
    return AnimatedContainer(
      duration: const Duration(milliseconds: 220),
      padding: const EdgeInsets.all(9),
      decoration: BoxDecoration(
        color: colors.$2,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(
          color: colors.$1.withValues(alpha: active ? 0.38 : 0.2),
        ),
        boxShadow: active
            ? [
                BoxShadow(
                  color: colors.$1.withValues(alpha: 0.08),
                  blurRadius: 0,
                  spreadRadius: 3,
                ),
              ]
            : null,
      ),
      child: Row(
        children: [
          Container(
            width: 29,
            height: 29,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: active ? colors.$1 : colors.$1.withValues(alpha: 0.11),
              borderRadius: BorderRadius.circular(10),
            ),
            child: stage.state == WorkflowStageState.complete
                ? Icon(Icons.check_rounded, size: 16, color: colors.$1)
                : Text(
                    stage.number.toString().padLeft(2, '0'),
                    style: TextStyle(
                      color: active ? Colors.white : colors.$1,
                      fontSize: 9,
                      fontWeight: FontWeight.w900,
                    ),
                  ),
          ),
          const SizedBox(width: 7),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  stage.title,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 10.5,
                    fontWeight: FontWeight.w800,
                  ),
                ),
                const SizedBox(height: 1),
                Text(
                  stage.caption,
                  style: TextStyle(
                    color: finalMuted(context),
                    fontSize: 8.5,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class OperationCard extends StatelessWidget {
  const OperationCard({
    super.key,
    required this.kicker,
    required this.title,
    required this.icon,
    required this.child,
    this.statusLabel,
    this.statusTone = StatusTone.neutral,
  });

  final String kicker;
  final String title;
  final IconData icon;
  final Widget child;
  final String? statusLabel;
  final StatusTone statusTone;

  @override
  Widget build(BuildContext context) {
    final colors = _toneColors(context, statusTone);
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(17),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Container(
                  width: 42,
                  height: 42,
                  decoration: BoxDecoration(
                    color: colors.$2,
                    borderRadius: BorderRadius.circular(14),
                  ),
                  child: Icon(icon, color: colors.$1, size: 21),
                ),
                const SizedBox(width: 11),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      SectionKicker(kicker),
                      const SizedBox(height: 4),
                      Text(
                        title,
                        style: Theme.of(context).textTheme.titleMedium,
                      ),
                    ],
                  ),
                ),
                if (statusLabel != null) ...[
                  const SizedBox(width: 8),
                  StatusPill(label: statusLabel!, tone: statusTone),
                ],
              ],
            ),
            const SizedBox(height: 17),
            child,
          ],
        ),
      ),
    );
  }
}

class ActionWrap extends StatelessWidget {
  const ActionWrap({super.key, required this.children});

  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    return Wrap(spacing: 8, runSpacing: 8, children: children);
  }
}

class InfoLine extends StatelessWidget {
  const InfoLine({
    super.key,
    required this.icon,
    required this.text,
    this.tone = StatusTone.primary,
  });

  final IconData icon;
  final String text;
  final StatusTone tone;

  @override
  Widget build(BuildContext context) {
    final colors = _toneColors(context, tone);
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Icon(icon, size: 18, color: colors.$1),
        const SizedBox(width: 8),
        Expanded(
          child: Text(text, style: Theme.of(context).textTheme.bodySmall),
        ),
      ],
    );
  }
}

class KeyValueItem {
  const KeyValueItem(this.label, this.value);

  final String label;
  final String value;
}

class KeyValueGrid extends StatelessWidget {
  const KeyValueGrid({super.key, required this.items});

  final List<KeyValueItem> items;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (context, constraints) {
        final width = constraints.maxWidth >= 420
            ? (constraints.maxWidth - 8) / 2
            : constraints.maxWidth;
        return Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            for (final item in items)
              Container(
                width: width,
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(
                  color: finalSurfaceSoft(context),
                  borderRadius: BorderRadius.circular(13),
                  border: Border.all(color: finalLine(context)),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      item.label,
                      style: Theme.of(context).textTheme.labelSmall,
                    ),
                    const SizedBox(height: 4),
                    Text(
                      item.value,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w800,
                      ),
                    ),
                  ],
                ),
              ),
          ],
        );
      },
    );
  }
}

class EmptyState extends StatelessWidget {
  const EmptyState({
    super.key,
    required this.icon,
    required this.title,
    required this.message,
    this.action,
  });

  final IconData icon;
  final String title;
  final String message;
  final Widget? action;

  @override
  Widget build(BuildContext context) {
    return Card(
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 34),
        child: Column(
          children: [
            Container(
              width: 58,
              height: 58,
              decoration: BoxDecoration(
                color: const Color(0xFFE8F0FF),
                borderRadius: BorderRadius.circular(19),
              ),
              child: Icon(icon, color: FinalPalette.primaryStrong, size: 29),
            ),
            const SizedBox(height: 16),
            Text(
              title,
              textAlign: TextAlign.center,
              style: Theme.of(context).textTheme.titleLarge,
            ),
            const SizedBox(height: 7),
            Text(
              message,
              textAlign: TextAlign.center,
              style: Theme.of(context).textTheme.bodySmall,
            ),
            if (action != null) ...[const SizedBox(height: 18), action!],
          ],
        ),
      ),
    );
  }
}

class ReadinessCheck {
  const ReadinessCheck({required this.label, required this.ready});

  final String label;
  final bool ready;
}

class ReadinessPanel extends StatelessWidget {
  const ReadinessPanel({super.key, required this.checks});

  final List<ReadinessCheck> checks;

  @override
  Widget build(BuildContext context) {
    final readyCount = checks.where((check) => check.ready).length;
    return OperationCard(
      kicker: 'Sistem durumu',
      title: 'Final hazırlık kontrolü',
      icon: Icons.fact_check_outlined,
      statusLabel: '$readyCount / ${checks.length}',
      statusTone: readyCount == checks.length
          ? StatusTone.success
          : StatusTone.primary,
      child: Column(
        children: [
          for (var index = 0; index < checks.length; index++) ...[
            Row(
              children: [
                Icon(
                  checks[index].ready
                      ? Icons.check_circle_rounded
                      : Icons.radio_button_unchecked_rounded,
                  size: 19,
                  color: checks[index].ready
                      ? FinalPalette.success
                      : finalMuted(context),
                ),
                const SizedBox(width: 9),
                Expanded(
                  child: Text(
                    checks[index].label,
                    style: const TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
              ],
            ),
            if (index != checks.length - 1) ...[
              const SizedBox(height: 10),
              Divider(color: finalLine(context), height: 1),
              const SizedBox(height: 10),
            ],
          ],
        ],
      ),
    );
  }
}

class ResultsPanel extends StatefulWidget {
  const ResultsPanel({super.key, required this.results});

  final Map<String, dynamic> results;

  @override
  State<ResultsPanel> createState() => _ResultsPanelState();
}

class _ResultsPanelState extends State<ResultsPanel> {
  String _selectedCategory = 'all';

  @override
  Widget build(BuildContext context) {
    final vehicle = Map<String, dynamic>.from(
      widget.results['arac_bilgisi'] as Map? ?? const {},
    );
    final detections = (widget.results['tespitler'] as List? ?? const [])
        .whereType<Map>()
        .map((item) => Map<String, dynamic>.from(item))
        .toList();
    final categories = <String>{
      for (final detection in detections)
        detection['kategori']?.toString() ?? 'diger',
    }.toList()..sort();
    final filtered = _selectedCategory == 'all'
        ? detections
        : detections
              .where(
                (detection) =>
                    detection['kategori']?.toString() == _selectedCategory,
              )
              .toList();
    final rawJson = const JsonEncoder.withIndent(' ').convert(widget.results);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Container(
          padding: const EdgeInsets.all(20),
          decoration: BoxDecoration(
            gradient: const LinearGradient(
              colors: [FinalPalette.primary, FinalPalette.primaryStrong],
              begin: Alignment.topLeft,
              end: Alignment.bottomRight,
            ),
            borderRadius: BorderRadius.circular(22),
          ),
          child: Row(
            children: [
              Container(
                width: 48,
                height: 48,
                decoration: BoxDecoration(
                  color: Colors.white.withValues(alpha: 0.15),
                  borderRadius: BorderRadius.circular(16),
                  border: Border.all(
                    color: Colors.white.withValues(alpha: 0.2),
                  ),
                ),
                child: const Icon(Icons.task_alt_rounded, color: Colors.white),
              ),
              const SizedBox(width: 13),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Text(
                      'Analiz tamamlandı',
                      style: TextStyle(
                        color: Colors.white,
                        fontSize: 18,
                        fontWeight: FontWeight.w800,
                      ),
                    ),
                    const SizedBox(height: 3),
                    Text(
                      '${widget.results['video_id'] ?? 'video.mp4'} · ${detections.length} tespit',
                      style: TextStyle(
                        color: Colors.white.withValues(alpha: 0.76),
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 14),
        OperationCard(
          kicker: 'Araç bilgisi',
          title: 'Ana araç sonucu',
          icon: Icons.directions_car_filled_outlined,
          statusLabel: _formatConfidence(vehicle['confidence_score']),
          statusTone: StatusTone.success,
          child: KeyValueGrid(
            items: [
              KeyValueItem('Araç tipi', _value(vehicle['tip'])),
              KeyValueItem('Plaka', _value(vehicle['plaka'])),
              KeyValueItem('Renk', _value(vehicle['renk'])),
              KeyValueItem(
                'Güven skoru',
                _formatConfidence(vehicle['confidence_score']),
              ),
            ],
          ),
        ),
        const SizedBox(height: 14),
        OperationCard(
          kicker: 'Zaman çizelgesi',
          title: 'Tespitler (${detections.length})',
          icon: Icons.analytics_outlined,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              SingleChildScrollView(
                scrollDirection: Axis.horizontal,
                child: Row(
                  children: [
                    ChoiceChip(
                      label: const Text('Tümü'),
                      selected: _selectedCategory == 'all',
                      onSelected: (_) =>
                          setState(() => _selectedCategory = 'all'),
                    ),
                    for (final category in categories) ...[
                      const SizedBox(width: 7),
                      ChoiceChip(
                        label: Text(_categoryLabel(category)),
                        selected: _selectedCategory == category,
                        onSelected: (_) =>
                            setState(() => _selectedCategory = category),
                      ),
                    ],
                  ],
                ),
              ),
              const SizedBox(height: 13),
              if (filtered.isEmpty)
                const Padding(
                  padding: EdgeInsets.symmetric(vertical: 12),
                  child: Text('Bu kategoride tespit bulunmuyor.'),
                )
              else
                for (var index = 0; index < filtered.length; index++) ...[
                  _DetectionRow(detection: filtered[index]),
                  if (index != filtered.length - 1) const SizedBox(height: 8),
                ],
              const SizedBox(height: 6),
              ExpansionTile(
                title: const Text('Ham results.json'),
                subtitle: const Text('Resmî çıktı alanlarını görüntüle'),
                children: [
                  Container(
                    constraints: const BoxConstraints(maxHeight: 430),
                    width: double.infinity,
                    padding: const EdgeInsets.all(13),
                    decoration: BoxDecoration(
                      color: Theme.of(context).brightness == Brightness.dark
                          ? const Color(0xFF070D16)
                          : const Color(0xFF0F172A),
                      borderRadius: BorderRadius.circular(14),
                    ),
                    child: SingleChildScrollView(
                      child: SelectableText(
                        rawJson,
                        style: const TextStyle(
                          color: Color(0xFFDCE7F5),
                          fontFamily: 'monospace',
                          fontSize: 11,
                          height: 1.45,
                        ),
                      ),
                    ),
                  ),
                ],
              ),
            ],
          ),
        ),
      ],
    );
  }
}

class _DetectionRow extends StatelessWidget {
  const _DetectionRow({required this.detection});

  final Map<String, dynamic> detection;

  @override
  Widget build(BuildContext context) {
    final category = detection['kategori']?.toString() ?? 'diger';
    final tone = switch (category) {
      'sofor_eylemi' => StatusTone.danger,
      'yolcu' || 'yolcu_bilgisi' => StatusTone.success,
      'nesne' || 'nesne_tespiti' => StatusTone.primary,
      _ => StatusTone.neutral,
    };
    final colors = _toneColors(context, tone);
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: finalSurfaceSoft(context),
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: finalLine(context)),
      ),
      child: Row(
        children: [
          Container(
            width: 48,
            padding: const EdgeInsets.symmetric(vertical: 8),
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: colors.$2,
              borderRadius: BorderRadius.circular(11),
            ),
            child: Text(
              '${_number(detection['zaman_saniye']).toStringAsFixed(1)} sn',
              style: TextStyle(
                color: colors.$1,
                fontSize: 10,
                fontWeight: FontWeight.w900,
              ),
            ),
          ),
          const SizedBox(width: 11),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  _label(detection['etiket']),
                  style: const TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w800,
                  ),
                ),
                const SizedBox(height: 3),
                Text(
                  _categoryLabel(category),
                  style: Theme.of(context).textTheme.labelSmall,
                ),
              ],
            ),
          ),
          const SizedBox(width: 8),
          Text(
            _formatConfidence(detection['confidence_score']),
            style: TextStyle(
              color: colors.$1,
              fontSize: 11,
              fontWeight: FontWeight.w900,
            ),
          ),
        ],
      ),
    );
  }
}

class TracePanel extends StatelessWidget {
  const TracePanel({super.key, required this.trace});

  final Map<String, dynamic> trace;

  @override
  Widget build(BuildContext context) {
    final items = (trace['items'] as List? ?? const [])
        .whereType<Map>()
        .map((item) => Map<String, dynamic>.from(item))
        .toList()
        .reversed
        .toList();
    return OperationCard(
      kicker: 'İzlenebilirlik',
      title: 'Bağlantı kayıtları',
      icon: Icons.hub_outlined,
      statusLabel: '${items.length} KAYIT',
      statusTone: items.isEmpty ? StatusTone.neutral : StatusTone.success,
      child: items.isEmpty
          ? Container(
              padding: const EdgeInsets.all(18),
              decoration: BoxDecoration(
                color: finalSurfaceSoft(context),
                borderRadius: BorderRadius.circular(14),
                border: Border.all(color: finalLine(context)),
              ),
              child: const InfoLine(
                icon: Icons.link_off_outlined,
                text: 'Bu oturum için bağlantı kaydı henüz oluşmadı.',
              ),
            )
          : Column(
              children: [
                for (var index = 0; index < items.length; index++) ...[
                  _TraceRow(item: items[index]),
                  if (index != items.length - 1) const SizedBox(height: 8),
                ],
              ],
            ),
    );
  }
}

class _TraceRow extends StatelessWidget {
  const _TraceRow({required this.item});

  final Map<String, dynamic> item;

  @override
  Widget build(BuildContext context) {
    final event = item['event']?.toString() ?? 'olay';
    final metadata = item.entries
        .where((entry) => entry.key != 'event')
        .map((entry) => '${_label(entry.key)}: ${entry.value}')
        .join(' · ');
    final isError =
        event.toLowerCase().contains('fail') ||
        event.toLowerCase().contains('error');
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: finalSurfaceSoft(context),
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: finalLine(context)),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Container(
            width: 34,
            height: 34,
            decoration: BoxDecoration(
              color: isError
                  ? const Color(0xFFFFF0F2)
                  : const Color(0xFFEBFBF3),
              borderRadius: BorderRadius.circular(11),
            ),
            child: Icon(
              isError ? Icons.error_outline : Icons.link_rounded,
              size: 18,
              color: isError ? FinalPalette.danger : FinalPalette.success,
            ),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  _label(event),
                  style: const TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w800,
                  ),
                ),
                if (metadata.isNotEmpty) ...[
                  const SizedBox(height: 4),
                  Text(metadata, style: Theme.of(context).textTheme.bodySmall),
                ],
              ],
            ),
          ),
        ],
      ),
    );
  }
}

(Color, Color) _toneColors(BuildContext context, StatusTone tone) {
  return switch (tone) {
    StatusTone.primary => (FinalPalette.primaryStrong, const Color(0xFFE8F0FF)),
    StatusTone.success => (FinalPalette.success, const Color(0xFFEBFBF3)),
    StatusTone.warning => (FinalPalette.warning, const Color(0xFFFFF7E8)),
    StatusTone.danger => (FinalPalette.danger, const Color(0xFFFFF0F2)),
    StatusTone.neutral => (finalMuted(context), finalSurfaceSoft(context)),
  };
}

String _value(Object? value) {
  final text = value?.toString().trim() ?? '';
  return text.isEmpty ? '—' : text;
}

double _number(Object? value) {
  if (value is num) return value.toDouble();
  return double.tryParse(value?.toString() ?? '') ?? 0;
}

String _formatConfidence(Object? value) {
  final score = _number(value);
  if (score <= 0) return '—';
  final percent = score <= 1 ? score * 100 : score;
  return '%${percent.toStringAsFixed(percent >= 99.95 ? 0 : 1)}';
}

String _categoryLabel(String value) {
  return switch (value) {
    'sofor_eylemi' => 'Sürücü eylemi',
    'yolcu' || 'yolcu_bilgisi' => 'Yolcu',
    'nesne' || 'nesne_tespiti' => 'Nesne',
    _ => _label(value),
  };
}

String _label(Object? value) {
  final raw = value?.toString().trim() ?? '';
  if (raw.isEmpty) return '—';
  final spaced = raw.replaceAll('_', ' ');
  return '${spaced[0].toUpperCase()}${spaced.substring(1)}';
}
