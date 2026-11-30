import 'package:flutter/material.dart';

/// Read-only marker for a task waiting on the owner. Phone approval is
/// BLOCKED by policy: this widget deliberately has no approve/deny control.
class ApprovalNotice extends StatelessWidget {
  const ApprovalNotice({super.key});

  static const text = 'Approve on the Mac HUD';

  @override
  Widget build(BuildContext context) {
    final c = Theme.of(context).colorScheme;
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(Icons.desktop_mac, size: 16, color: c.tertiary),
        const SizedBox(width: 4),
        Text(text, style: TextStyle(color: c.tertiary)),
      ],
    );
  }
}
