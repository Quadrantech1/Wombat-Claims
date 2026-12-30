import { spawn } from 'child_process';
import { promises as fs } from 'fs';
import path from 'path';

type JsonRecord = Record<string, unknown>;

export interface RapidOcrNotebookExtraction {
    workDirectory: string;
    metadata: {
        total_documents: number;
        documents: unknown[];
    };
    petGroups: unknown[];
}

function isRecord(value: unknown): value is JsonRecord {
    return typeof value === 'object' && value !== null && !Array.isArray(value);
}

async function readJson(filePath: string): Promise<unknown> {
    const content = await fs.readFile(filePath, 'utf8');
    try {
        return JSON.parse(content) as unknown;
    } catch (error) {
        throw new Error(`Invalid JSON in ${filePath}: ${String(error)}`);
    }
}

function runNotebook(
    pythonExecutable: string,
    runnerPath: string,
    notebookPath: string,
    inputDirectory: string,
    outputDirectory: string,
    notebookDirectory: string
): Promise<void> {
    return new Promise((resolve, reject) => {
        const child = spawn(
            pythonExecutable,
            [
                '-u',
                runnerPath,
                '--notebook',
                notebookPath,
                '--input-dir',
                inputDirectory,
                '--output-dir',
                outputDirectory
            ],
            {
                cwd: notebookDirectory,
                env: { ...process.env, TOKENIZERS_PARALLELISM: 'false' },
                windowsHide: true
            }
        );
        let stderr = '';
        child.stdout.resume();
        child.stderr.setEncoding('utf8');
        child.stderr.on('data', (chunk: string) => {
            stderr = `${stderr}${chunk}`.slice(-4000);
        });
        child.once('error', error => {
            reject(new Error(`Could not start RapidOCR notebook runner (${pythonExecutable}): ${error.message}`));
        });
        child.once('close', code => {
            if (code === 0) {
                resolve();
                return;
            }
            reject(new Error(`RapidOCR notebook runner exited with code ${code}. ${stderr.trim()}`));
        });
    });
}

export async function runOrcaBpiRapidOcrNotebook(documentPath: string): Promise<RapidOcrNotebookExtraction> {
    const resolvedDocumentPath = path.resolve(documentPath);
    const documentStats = await fs.stat(resolvedDocumentPath);
    if (!documentStats.isFile()) {
        throw new Error(`OCR input is not a file: ${resolvedDocumentPath}`);
    }

    const projectRoot = process.cwd();
    const notebookDirectory = path.join(projectRoot, 'notebook');
    const notebookPath = path.join(notebookDirectory, 'ORCA_BPI_code_5.ipynb');
    const runnerPath = path.resolve(projectRoot, 'scripts', 'run_orca_bpi_rapidocr.py');
    const inputDirectory = path.dirname(resolvedDocumentPath);
    const workDirectory = path.join(
        notebookDirectory,
        'outputs',
        path.parse(resolvedDocumentPath).name
    );
    const pythonDirectory = process.platform === 'win32' ? 'Scripts' : 'bin';
    const pythonName = process.platform === 'win32' ? 'python.exe' : 'python';
    const pythonExecutable = process.env.ORCA_BPI_PYTHON
        ?? path.join(
            projectRoot,
            '.venv',
            pythonDirectory,
            pythonName
        );
    await fs.access(pythonExecutable);

    await runNotebook(
        pythonExecutable,
        runnerPath,
        notebookPath,
        inputDirectory,
        workDirectory,
        notebookDirectory
    );

    const metadata = await readJson(path.join(workDirectory, 'all_extracted_metadata.json'));
    const petGroups = await readJson(path.join(workDirectory, 'pet_wise_line_items.json'));
    if (
        !isRecord(metadata)
        || typeof metadata.total_documents !== 'number'
        || !Array.isArray(metadata.documents)
        || !Array.isArray(petGroups)
    ) {
        throw new Error(`RapidOCR notebook exports are missing expected metadata or pet groups in ${workDirectory}.`);
    }

    return {
        workDirectory,
        metadata: {
            total_documents: metadata.total_documents,
            documents: metadata.documents
        },
        petGroups
    };
}
