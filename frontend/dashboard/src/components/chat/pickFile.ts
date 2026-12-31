/** Opens the file chooser. Nothing happens when the user closes it without a file. */
export function pickFile(accept: string, onFile: (file: File) => void): void {
  const input = document.createElement('input');
  input.type = 'file';
  input.accept = accept;
  input.onchange = () => {
    const file = input.files?.[0];
    if (file) onFile(file);
  };
  input.click();
}

/** The same for several files at once. */
export function pickFiles(onFiles: (files: File[]) => void): void {
  const input = document.createElement('input');
  input.type = 'file';
  input.multiple = true;
  input.onchange = () => {
    if (input.files?.length) onFiles([...input.files]);
  };
  input.click();
}

export const DOCUMENT_TYPES = '.txt,.md,.docx';
