import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;

import 'app.dart';
import 'state/credential_store.dart';
import 'state/session.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  final session = SessionController(
    clientFactory: http.Client.new,
    store: SecureCredentialStore(),
  );
  runApp(JarvisCompanionApp(session: session));
  await session.restore();
}
