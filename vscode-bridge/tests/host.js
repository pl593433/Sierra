const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const { execFile } = require('node:child_process');
const { promisify } = require('node:util');
const vscode = require('vscode');

const exec = promisify(execFile);
const operations = process.env.SIERRA_TEST_REPO;
const environment = { ...process.env, PYTHONPATH: operations, PYTHONUNBUFFERED: '1' };

async function cli(operation, args = {}) {
    const call = await exec(process.env.SIERRA_TEST_PYTHON,
        ['-m', 'core.vscode_actions', operation, JSON.stringify(args)], { env: environment });
    return JSON.parse(call.stdout);
}

exports.run = async function () {
    const root = vscode.workspace.workspaceFolders[0].uri.fsPath;
    const lease = path.join(process.env.SIERRA_VSCODE_HOME, 'session.json');
    const extension = vscode.extensions.getExtension('SierraLocal.sierra-development-bridge');
    assert.ok(extension, 'The development extension must be installed or loaded.');
    await assert.rejects(fs.access(lease), 'Opening a fresh workspace must not start a listener.');
    assert.equal((await cli('status')).data.connected, false);
    if (process.env.SIERRA_TEST_RESTRICTED === '1') {
        assert.equal(vscode.workspace.isTrusted, false);
        assert.equal(await vscode.commands.executeCommand('sierraBridge.start'), false);
        await assert.rejects(fs.access(lease));
        await fs.writeFile(path.join(path.dirname(process.env.SIERRA_VSCODE_HOME), 'restricted.json'),
            JSON.stringify({ restrictedWorkspaceDenied: true }));
        return;
    }
    const config = path.join(process.env.SIERRA_VSCODE_HOME, 'workspace.json');
    const savedConfig = await fs.readFile(config, 'utf8');
    try {
        await fs.writeFile(config, JSON.stringify({ root: path.dirname(root) }));
        assert.equal(await vscode.commands.executeCommand('sierraBridge.start'), false);
    } finally {
        await fs.writeFile(config, savedConfig);
    }
    assert.equal(await vscode.commands.executeCommand('sierraBridge.start'), true);
    const diagnostics = vscode.languages.createDiagnosticCollection('sierra-acceptance');
    const documentPath = path.join(root, 'app.js');
    try {
        const status = await cli('status');
        assert.equal(status.data.connected, true);
        assert.equal(status.data.trusted, true);
        assert.equal(status.data.root, root);
        for (const [name, text] of [
            ['index.html', '<!doctype html>\n<title>Sierra acceptance</title>\n<script src="app.js"></script>\n'],
            ['style.css', 'body { color: #141414; }\n'],
            ['app.js', 'function greet() { return "before"; }\ngreet();\n'],
        ]) {
            assert.equal((await cli('create_file', { path: name, text })).data.created, name);
        }
        await fs.symlink(path.join(root, 'index.html'), path.join(root, 'linked.html'));
        for (const file of ['linked.html', '../other.html', '.env']) {
            await assert.rejects(cli('read_file', { path: file }), error =>
                JSON.parse(error.stdout).code === 'path');
        }
        const read = (await cli('read_file', { path: 'app.js' })).data;
        const edits = [{ path: 'app.js', version: read.version, revision: read.revision,
            edits: [{ start: [0, 27], end: [0, 33], text: 'after' }] }];
        const preview = (await cli('preview_diff', { changes: edits })).data;
        assert.equal(preview.files[0].removed, 'before');
        const changed = await cli('apply_edit', { changes: edits });
        assert.ok(changed.data.checkpoint);
        const pending = (await cli('read_file', { path: 'app.js' })).data;
        assert.equal(pending.dirty, true);
        assert.match(pending.text, /"after"/);
        await cli('save_file', { path: 'app.js', version: pending.version, revision: pending.revision });
        assert.match(await fs.readFile(documentPath, 'utf8'), /"after"/);

        // Change a real VS Code buffer between requests to exercise conflict and ownership handling.
        const doc = await vscode.workspace.openTextDocument(vscode.Uri.file(documentPath));
        const userEdit = new vscode.WorkspaceEdit();
        userEdit.insert(doc.uri, new vscode.Position(0, 0), '// user edit\n');
        assert.equal(await vscode.workspace.applyEdit(userEdit), true);
        const dirty = (await cli('read_file', { path: 'app.js' })).data;
        for (const [version, revision, code] of [[pending.version, pending.revision, 'conflict'],
            [dirty.version, dirty.revision, 'dirty']]) {
            try {
                await cli('apply_edit', { changes: [{ ...edits[0], version, revision,
                    edits: [{ start: [0, 0], end: [0, 0], text: '// rejected\n' }] }] });
                assert.fail('An unsafe edit was accepted');
            } catch (error) {
                assert.equal(JSON.parse(error.stdout).code, code);
            }
        }
        assert.match(doc.getText(), /^\/\/ user edit/);
        diagnostics.set(doc.uri, [new vscode.Diagnostic(new vscode.Range(0, 0, 0, 1),
            'Acceptance diagnostic', vscode.DiagnosticSeverity.Warning)]);
        const first = (await cli('diagnostics', { delta: true })).data;
        assert.equal(first.added.some(row => row.message === 'Acceptance diagnostic'), true);
        diagnostics.clear();
        assert.equal((await cli('diagnostics', { delta: true })).data.resolved.some(
            row => row.message === 'Acceptance diagnostic'), true);
        for (let attempt = 0; attempt < 20; attempt++) {
            const symbols = (await cli('symbols', { path: 'app.js' })).data.symbols;
            if (symbols.some(row => row.name === 'greet')) { break; }
            assert.ok(attempt < 19, 'Built-in JavaScript language provider did not return greet.');
            await new Promise(resolve => setTimeout(resolve, 200));
        }

        const executed = await exec(process.env.SIERRA_TEST_PYTHON, ['tests/vscode_live_processes.py'],
            { env: environment, cwd: operations, timeout: 55_000 });
        console.log(executed.stdout);
        await vscode.workspace.getConfiguration('sierraBridge').update('idleSeconds', 5,
            vscode.ConfigurationTarget.Global);
        await cli('disconnect');
        for (let attempt = 0; attempt < 20; attempt++) {
            if ((await cli('status')).data.connected === false) { break; }
            assert.ok(attempt < 19, 'The connection did not close after disconnect.');
            await new Promise(resolve => setTimeout(resolve, 50));
        }
        assert.equal(await vscode.commands.executeCommand('sierraBridge.start'), true);
        assert.equal((await cli('connect')).data.connected, true);
        await new Promise(resolve => setTimeout(resolve, 5500));
        await assert.rejects(fs.access(lease));
        assert.equal((await cli('status')).data.connected, false);
        await fs.writeFile(path.join(path.dirname(process.env.SIERRA_VSCODE_HOME), 'acceptance.json'),
            JSON.stringify({ host: 'passed', measurements: JSON.parse(executed.stdout.trim().split('\n').at(-1)) }, null, 2));
    } finally {
        diagnostics.dispose();
        await vscode.commands.executeCommand('sierraBridge.stop');
    }
};
