/**
 * The files sūveryn reads (suveryn_documents.formats on the server): PDF, Word (.docx, .docm, .doc), Excel (.xlsx, .xlsm, .xls), PowerPoint (.pptx, .pptm, .ppt),
 * OpenDocument (.odt, .ods, .odp), Markdown (.md), CSV, TSV, text (.txt), JSON, XML, HTML, and photos and scans (JPEG, PNG,
 * TIFF, WebP). The server checks every upload; these lists only steer the file picker.
 * ``ACCEPTED_FILES`` adds a .zip of them and an email (.eml): each file inside, and each attachment, becomes a
 * document; ``DOCUMENT_FILES`` is the documents alone.
 */
export const DOCUMENT_FILES = [
  ".pdf", "application/pdf",
  ".docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  ".xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  ".pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation",
  ".doc", "application/msword",
  ".xls", "application/vnd.ms-excel",
  ".ppt", "application/vnd.ms-powerpoint",
  ".docm", "application/vnd.ms-word.document.macroEnabled.12",
  ".xlsm", "application/vnd.ms-excel.sheet.macroEnabled.12",
  ".pptm", "application/vnd.ms-powerpoint.presentation.macroEnabled.12",
  ".odt", "application/vnd.oasis.opendocument.text",
  ".ods", "application/vnd.oasis.opendocument.spreadsheet",
  ".odp", "application/vnd.oasis.opendocument.presentation",
  ".md", ".markdown", "text/markdown",
  ".csv", "text/csv",
  ".tsv", "text/tab-separated-values",
  ".txt", "text/plain",
  ".json", "application/json",
  ".xml", "application/xml", "text/xml",
  ".html", ".htm", "text/html",
  ".jpg", ".jpeg", "image/jpeg",
  ".png", "image/png",
  ".tif", ".tiff", "image/tiff",
  ".webp", "image/webp",
];
export const ACCEPTED_FILES = [...DOCUMENT_FILES, ".zip", "application/zip", "application/x-zip-compressed", ".eml", "message/rfc822"];

/** A document's file extension, to drop from names made from it ("deed.docx" -> "deed"). */
export const DOCUMENT_EXTENSION = /\.(pdf|doc[xm]?|xls[xm]?|ppt[xm]?|odt|ods|odp|md|markdown|csv|tsv|txt|json|xml|html?|eml|jpe?g|png|tiff?|webp)$/i;

const NAMES: Record<string, string> = { docx: "Word", xlsx: "Excel", pptx: "PowerPoint", doc: "Word", xls: "Excel", ppt: "PowerPoint", docm: "Word", xlsm: "Excel", pptm: "PowerPoint", odt: "ODT", ods: "ODS", odp: "ODP", md: "Markdown", markdown: "Markdown", csv: "CSV", tsv: "TSV",
                                         txt: "TXT", json: "JSON", xml: "XML", html: "HTML", htm: "HTML", eml: "EML",
                                         jpg: "JPEG", jpeg: "JPEG", png: "PNG", tif: "TIFF", tiff: "TIFF", webp: "WebP" };

/** The format's name ("Word", "Excel", "JPEG"); "" for a PDF. The same word in every language. */
export function formatName(filename: string): string {
  return NAMES[filename.split(".").pop()?.toLowerCase() ?? ""] ?? "";
}
