import 'package:flutter/material.dart';

import 'screens/home_screen.dart';
import 'screens/login_screen.dart';
import 'state/session.dart';

class JarvisCompanionApp extends StatelessWidget {
  const JarvisCompanionApp({
    super.key,
    required this.session,
    this.pollInterval = const Duration(seconds: 10),
  });

  final SessionController session;

  /// Auto-refresh period for dashboard/feed. Null disables polling (tests).
  final Duration? pollInterval;

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'JARVIS Companion',
      theme: ThemeData(
        colorScheme: ColorScheme.fromSeed(
          seedColor: const Color(0xFF00B4D8),
          brightness: Brightness.dark,
        ),
        useMaterial3: true,
      ),
      home: ListenableBuilder(
        listenable: session,
        builder: (context, _) {
          switch (session.status) {
            case SessionStatus.restoring:
              return const Scaffold(
                  body: Center(child: CircularProgressIndicator()));
            case SessionStatus.signedIn:
              return HomeScreen(
                  key: const ValueKey('home'),
                  session: session,
                  pollInterval: pollInterval);
            case SessionStatus.signedOut:
            case SessionStatus.signingIn:
              return LoginScreen(
                  key: const ValueKey('login'), session: session);
          }
        },
      ),
    );
  }
}
