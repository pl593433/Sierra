import 'package:flutter_test/flutter_test.dart';
import 'package:local_counter/main.dart' as app;

void main() {
  testWidgets('increments once', (tester) async {
    app.main();
    await tester.pumpAndSettle();
    expect(find.text('0'), findsOneWidget);
    await tester.tap(find.byTooltip('Increment'));
    await tester.pump();
    expect(find.text('1'), findsOneWidget);
  });
}
