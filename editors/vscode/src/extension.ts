// Starts `toolwise lsp` and connects it to VS Code. All checking happens in the
// language server; this file only launches it and passes the settings on.
import * as vscode from "vscode";
import {
  LanguageClient,
  LanguageClientOptions,
  ServerOptions,
  TransportKind,
} from "vscode-languageclient/node";

let client: LanguageClient | undefined;
let output: vscode.OutputChannel | undefined;

const DOCUMENTS = [
  { scheme: "file", language: "python" },
  { scheme: "file", language: "typescript" },
  { scheme: "file", language: "typescriptreact" },
  { scheme: "file", language: "javascript" },
  { scheme: "file", language: "javascriptreact" },
];

async function start(): Promise<void> {
  const config = vscode.workspace.getConfiguration("toolwise");
  if (!config.get<boolean>("enable", true)) {
    return;
  }
  const command = config.get<string>("path", "toolwise") || "toolwise";
  output = output ?? vscode.window.createOutputChannel("toolwise");
  const serverOptions: ServerOptions = {
    command,
    args: ["lsp"],
    transport: TransportKind.stdio,
  };
  const clientOptions: LanguageClientOptions = {
    documentSelector: DOCUMENTS,
    outputChannel: output,
  };
  client = new LanguageClient("toolwise", "toolwise", serverOptions, clientOptions);
  try {
    await client.start();
  } catch (error) {
    client = undefined;
    const message = error instanceof Error ? error.message : String(error);
    void vscode.window.showErrorMessage(
      `toolwise could not start "${command} lsp" (${message}). ` +
        'Install it with: pip install "toolwise-mcp[lsp,ts]", or set toolwise.path.'
    );
  }
}

async function stop(): Promise<void> {
  if (client) {
    const running = client;
    client = undefined;
    await running.stop();
  }
}

export async function activate(context: vscode.ExtensionContext): Promise<void> {
  context.subscriptions.push(
    vscode.commands.registerCommand("toolwise.restart", async () => {
      await stop();
      await start();
    }),
    vscode.workspace.onDidChangeConfiguration(async (event) => {
      if (event.affectsConfiguration("toolwise")) {
        await stop();
        await start();
      }
    })
  );
  await start();
}

export async function deactivate(): Promise<void> {
  await stop();
}
