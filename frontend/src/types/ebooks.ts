export interface EditableEbook {
  id: string;
  title: string;
  authors: string[];
  available: boolean;
  has_cover?: boolean;
  has_custom_cover?: boolean;
  language?: string | null;
  description?: string | null;
  identifiers?: string[];
  edition: Edition | null;
}

export interface Edition {
  id: string;
  title: string;
  isbn: string | null;
  publisher: string | null;
  published: string | null;
}

export interface Work {
  id: string;
  title: string;
  authors: string[];
  edition: Edition | null;
  cover?: string | null;
  year?: number | null;
  in_library?: boolean;
}

export interface Book extends EditableEbook {
  imported_at?: string | null;
  monitored: boolean;
  wanted: boolean;
  message: string | null;
  download: { title: string; protocol: string; needs_review: boolean } | null;
}
