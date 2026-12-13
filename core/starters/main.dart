import 'package:flutter/material.dart';

void main() => runApp(const MaterialApp(home: Counter()));

class Counter extends StatefulWidget {
  const Counter({super.key});
  @override
  State<Counter> createState() => _CounterState();
}

class _CounterState extends State<Counter> {
  int value = 0;
  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('Local counter')),
    body: Center(child: Text('$value', style: Theme.of(context).textTheme.displayLarge)),
    floatingActionButton: FloatingActionButton(
      tooltip: 'Increment', onPressed: () => setState(() => value++),
      child: const Icon(Icons.add),
    ),
  );
}
