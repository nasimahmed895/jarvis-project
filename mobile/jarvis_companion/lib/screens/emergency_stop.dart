import 'package:flutter/material.dart';

import '../api/errors.dart';
import '../state/session.dart';

/// Emergency stop (POST /api/killswitch action=trigger). Always asks for
/// confirmation first. Resetting the stop is only possible on the Mac HUD.
class EmergencyStopButton extends StatelessWidget {
  const EmergencyStopButton({super.key, required this.session});
  final SessionController session;

  Future<void> _press(BuildContext context) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        key: const Key('killswitchDialog'),
        title: const Text('Emergency stop?'),
        content: const Text(
            'This immediately stops JARVIS on the Mac. It can only be '
            'resumed by the owner at the Mac HUD.'),
        actions: [
          TextButton(
            key: const Key('killswitchCancel'),
            onPressed: () => Navigator.of(ctx).pop(false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            key: const Key('killswitchConfirm'),
            style: FilledButton.styleFrom(
                backgroundColor: Theme.of(ctx).colorScheme.error),
            onPressed: () => Navigator.of(ctx).pop(true),
            child: const Text('STOP JARVIS'),
          ),
        ],
      ),
    );
    if (ok != true || !context.mounted) return;
    final messenger = ScaffoldMessenger.of(context);
    try {
      final active = await session.run((api) => api.triggerKillswitch());
      messenger.showSnackBar(SnackBar(
          content: Text(active
              ? 'Emergency stop engaged.'
              : 'Server did not confirm the stop.')));
    } on ApiException catch (e) {
      messenger.showSnackBar(
          SnackBar(content: Text('Emergency stop failed: ${e.message}')));
    }
  }

  @override
  Widget build(BuildContext context) {
    return IconButton(
      key: const Key('emergencyStopButton'),
      tooltip: 'Emergency stop',
      color: Theme.of(context).colorScheme.error,
      icon: const Icon(Icons.dangerous),
      onPressed: () => _press(context),
    );
  }
}
