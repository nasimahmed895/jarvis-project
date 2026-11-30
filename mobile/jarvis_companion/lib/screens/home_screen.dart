import 'package:flutter/material.dart';

import '../state/session.dart';
import 'dashboard_screen.dart';
import 'emergency_stop.dart';
import 'feed_screen.dart';
import 'tasks_screen.dart';

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key, required this.session, this.pollInterval});
  final SessionController session;
  final Duration? pollInterval;

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  int _tab = 0;

  Future<void> _menu(String value) async {
    if (value == 'logout') {
      await widget.session.logout();
    } else if (value == 'revoke') {
      final ok = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          key: const Key('revokeDialog'),
          title: const Text('Revoke all devices?'),
          content: const Text(
              'Every paired device and every open session, including this '
              'phone, will be signed out.'),
          actions: [
            TextButton(
                onPressed: () => Navigator.of(ctx).pop(false),
                child: const Text('Cancel')),
            FilledButton(
                key: const Key('revokeConfirm'),
                onPressed: () => Navigator.of(ctx).pop(true),
                child: const Text('Revoke all')),
          ],
        ),
      );
      if (ok != true) return;
      final err = await widget.session.revokeAllDevices();
      if (err != null && mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text('Revoke failed: $err')));
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = widget.session;
    final pages = [
      DashboardScreen(session: s, pollInterval: widget.pollInterval),
      TasksScreen(session: s),
      FeedScreen(session: s, pollInterval: widget.pollInterval),
    ];
    return Scaffold(
      appBar: AppBar(
        title: const Text('JARVIS'),
        actions: [
          EmergencyStopButton(session: s),
          PopupMenuButton<String>(
            key: const Key('accountMenu'),
            onSelected: _menu,
            itemBuilder: (_) => const [
              PopupMenuItem(
                  key: Key('logoutItem'), value: 'logout', child: Text('Log out')),
              PopupMenuItem(
                  key: Key('revokeItem'),
                  value: 'revoke',
                  child: Text('Revoke all devices')),
            ],
          ),
        ],
      ),
      body: IndexedStack(index: _tab, children: pages),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _tab,
        onDestinationSelected: (i) => setState(() => _tab = i),
        destinations: const [
          NavigationDestination(
              icon: Icon(Icons.dashboard_outlined), label: 'Status'),
          NavigationDestination(icon: Icon(Icons.checklist), label: 'Tasks'),
          NavigationDestination(
              icon: Icon(Icons.notifications_outlined), label: 'Activity'),
        ],
      ),
    );
  }
}
