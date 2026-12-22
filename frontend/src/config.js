// No deployed hostname is hardcoded here: the repo is public and Fardin does not
// want the backend URL in it. Production supplies VITE_API_BASE_URL; a local dev
// build falls back to the backend on localhost so `npm run dev` still works.
const configuredBaseUrl = import.meta.env.VITE_API_BASE_URL;
const localDevFallback = import.meta.env.DEV ? 'http://localhost:8000' : '';

export const API_BASE_URL = (configuredBaseUrl || localDevFallback).replace(/\/+$/, '');

export const SUPABASE_URL = (import.meta.env.VITE_SUPABASE_URL || '').replace(/\/+$/, '');
export const SUPABASE_ANON_KEY = import.meta.env.VITE_SUPABASE_ANON_KEY || '';

export const CLASS_METADATA = {
  mel: { name: 'Melanoma', risk: 'urgent', riskLabel: 'See doctor urgently' },
  nv: { name: 'Melanocytic Nevi', risk: 'benign', riskLabel: 'Benign' },
  bcc: { name: 'Basal Cell Carcinoma', risk: 'urgent', riskLabel: 'See doctor urgently' },
  akiec: { name: "Actinic Keratoses / Bowen's Disease", risk: 'monitor', riskLabel: 'Monitor' },
  bkl: { name: 'Benign Keratosis-like Lesions', risk: 'benign', riskLabel: 'Benign' },
  df: { name: 'Dermatofibroma', risk: 'benign', riskLabel: 'Benign' },
  vasc: { name: 'Vascular Lesions', risk: 'benign', riskLabel: 'Benign' }
};

export const STATIC_KNOWLEDGE_CARDS = {
  mel: 'Malignant melanocytic neoplasm. Requires urgent formal clinical evaluation, dermoscopic inspection, and potential excision biopsy.',
  nv: 'Common benign mole produced by proliferation of melanocytes. Routine periodic self-monitoring recommended.',
  bcc: 'Slow-growing locally invasive epidermal skin cancer. Requires specialist evaluation for excision or Mohs micrographic surgery.',
  akiec: 'Pre-cancerous keratinocytic intraepidermal neoplasm caused by chronic ultraviolet radiation damage.',
  bkl: 'Benign epidermal lesion such as seborrheic keratosis, solar lentigo, or lichen planus-like keratosis.',
  df: 'Benign cutaneous fibrohistiocytic lesion, commonly found on extremities with characteristic dimple sign.',
  vasc: 'Benign vascular proliferation including cherry angiomas, pyogenic granulomas, or hemangiomas.',
  'Melanoma': 'Malignant melanocytic neoplasm. Requires urgent formal clinical evaluation, dermoscopic inspection, and potential excision biopsy.',
  'Melanocytic Nevi': 'Common benign mole produced by proliferation of melanocytes. Routine periodic self-monitoring recommended.',
  'Melanocytic Nevus': 'Common benign mole produced by proliferation of melanocytes. Routine periodic self-monitoring recommended.',
  'Basal Cell Carcinoma': 'Slow-growing locally invasive epidermal skin cancer. Requires specialist evaluation for excision or Mohs micrographic surgery.',
  "Actinic Keratoses / Bowen's Disease": 'Pre-cancerous keratinocytic intraepidermal neoplasm caused by chronic ultraviolet radiation damage.',
  'Actinic Keratosis': 'Pre-cancerous keratinocytic intraepidermal neoplasm caused by chronic ultraviolet radiation damage.',
  'Benign Keratosis-like Lesions': 'Benign epidermal lesion such as seborrheic keratosis, solar lentigo, or lichen planus-like keratosis.',
  'Benign Keratosis': 'Benign epidermal lesion such as seborrheic keratosis, solar lentigo, or lichen planus-like keratosis.',
  'Dermatofibroma': 'Benign cutaneous fibrohistiocytic lesion, commonly found on extremities with characteristic dimple sign.',
  'Vascular Lesions': 'Benign vascular proliferation including cherry angiomas, pyogenic granulomas, or hemangiomas.',
  'Vascular Lesion': 'Benign vascular proliferation including cherry angiomas, pyogenic granulomas, or hemangiomas.'
};
