import React, { useEffect, useRef, useState } from "react";
import { Sun, Activity, AlertTriangle, ShieldCheck, HelpCircle, User, ChevronDown, ChevronUp } from "lucide-react";
import { SoftAurora } from "@/components/ui/soft-aurora";
import TechText from "@/components/ui/TechText";
import { Stepper } from "@/components/ui/stepper";
import { FileUpload } from "@/components/ui/file-upload";
import { CameraCapture } from "@/components/ui/camera-capture";
import { Button } from "@/components/ui/stateful-button";
import { ImageScanLoader } from "@/components/ui/image-scan-loader";
import { SpotlightCard } from "@/components/ui/spotlight-card";
import { Alert, AlertTitle, AlertDescription } from "@/components/ui/alert";
import { API_BASE_URL } from "@/config";
import { getAccessToken } from "@/lib/auth";

const WORKFLOW_STEPS = [
  { id: 1, title: "1. Capture" },
  { id: 2, title: "2. Standardize" },
  { id: 3, title: "3. Analysis" },
  { id: 4, title: "4. Clinical Report" },
];

const MAX_UPLOAD_SIDE = 1024;
const MAX_UPLOAD_BYTES = 3.8 * 1024 * 1024;

// Phone photos are 12MP+; the model only needs 448x448. Downscale in the
// browser so uploads stay well below Vercel's 4.5 MB request body limit.
async function downscaleImage(file, maxSide = MAX_UPLOAD_SIDE) {
  try {
    const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
    const scale = Math.min(1, maxSide / Math.max(bitmap.width, bitmap.height));
    if (scale === 1 && file.size < 1.5 * 1024 * 1024) {
      bitmap.close?.();
      return file;
    }
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    bitmap.close?.();
    let blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.92));
    if (blob && blob.size > MAX_UPLOAD_BYTES) {
      blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.78));
    }
    if (!blob) return file;
    const name = (file.name || "upload").replace(/\.[^.]+$/, "") + ".jpg";
    return new File([blob], name, { type: "image/jpeg" });
  } catch {
    if (file.size > 4 * 1024 * 1024) {
      throw new Error("Image exceeds the 4 MB upload limit and could not be resized in this browser.");
    }
    return file; // fall back to the original if small enough
  }
}

export default function ScanScreen({ onAnalysisComplete, addToast }) {
  const [selectedFiles, setSelectedFiles] = useState([]);
  const [previewUrl, setPreviewUrl] = useState(null);
  const [isAnalyzing, setIsAnalyzing] = useState(false);
  const [showMetadata, setShowMetadata] = useState(false);
  const [patientAge, setPatientAge] = useState("");
  const [patientSex, setPatientSex] = useState("");
  const [anatomicalSite, setAnatomicalSite] = useState("");
  const [historyOfMelanoma, setHistoryOfMelanoma] = useState(false);
  const completionTimerRef = useRef(null);

  useEffect(() => {
    return () => {
      if (completionTimerRef.current) {
        clearTimeout(completionTimerRef.current);
      }
    };
  }, []);

  const handleFilesChange = (files) => {
    setSelectedFiles(files);
    if (files && files[0]) {
      const reader = new FileReader();
      reader.onload = (e) => setPreviewUrl(e.target.result);
      reader.readAsDataURL(files[0]);
    } else {
      setPreviewUrl(null);
    }
  };

  const handleAnalyzeClick = async () => {
    if (!selectedFiles.length) {
      if (addToast) {
        addToast({
          type: "error",
          title: "Image Required",
          message: "Please upload or capture a skin lesion image before starting analysis.",
        });
      }
      return;
    }

    setIsAnalyzing(true);
    let uploadFile;
    try {
      uploadFile = await downscaleImage(selectedFiles[0]);
    } catch (err) {
      setIsAnalyzing(false);
      addToast?.({ type: "error", title: "Image Too Large", message: err.message });
      return;
    }
    const formData = new FormData();
    formData.append("file", uploadFile);
    formData.append("save_to_cloud", "true");

    // Optional patient metadata (forwarded to Groq LPU clinical narrative)
    if (patientAge !== "") {
      const parsedAge = Number.parseInt(patientAge, 10);
      if (Number.isNaN(parsedAge) || parsedAge < 1 || parsedAge > 120) {
        setIsAnalyzing(false);
        addToast?.({
          type: "error",
          title: "Invalid Age",
          message: "Patient age must be between 1 and 120, or left blank.",
        });
        return;
      }
      formData.append("age", String(parsedAge));
    }
    if (patientSex) {
      formData.append("sex", patientSex);
    }
    if (anatomicalSite.trim()) {
      formData.append("anatomical_site", anatomicalSite.trim());
    }
    if (historyOfMelanoma) {
      formData.append("history_of_melanoma", "true");
    }

    try {
      const token = await getAccessToken();
      const headers = token ? { Authorization: `Bearer ${token}` } : undefined;
      const response = await fetch(`${API_BASE_URL}/predict`, {
        method: "POST",
        headers,
        body: formData,
      });

      if (!response.ok) {
        let errorMessage = `Analysis failed (HTTP ${response.status})`;
        try {
          const errBody = await response.json();
          if (typeof errBody?.detail === "string") {
            errorMessage = errBody.detail;
          } else if (errBody?.detail?.message) {
            errorMessage = `Image quality issue: ${errBody.detail.message}. Please retake in clear, bright lighting.`;
          }
        } catch {
          // keep generic HTTP status message
        }
        throw new Error(errorMessage);
      }

      const data = await response.json();
      // Keep loader running briefly so animations finish smoothly
      completionTimerRef.current = setTimeout(() => {
        setIsAnalyzing(false);
        if (onAnalysisComplete) {
          onAnalysisComplete(data, previewUrl);
        }
        if (addToast) {
          addToast({
            type: "success",
            title: "Analysis Complete",
            message: `Identified ${data.class_name} with ${(data.confidence * 100).toFixed(1)}% confidence.`,
          });
        }
      }, 1800);
    } catch (err) {
      setIsAnalyzing(false);
      if (addToast) {
        addToast({
          type: "error",
          title: "Inference Error",
          message: err.message || "Failed to reach inference server.",
        });
      }
    }
  };

  return (
    <div className="relative w-full">
      {/* 5. Image Scan Loader Overlay */}
      <ImageScanLoader active={isAnalyzing} imagePreview={previewUrl} />

      {/* 8. Hero with Soft Aurora Background */}
      <SoftAurora className="pt-28 pb-14 px-4 text-center">
        <div className="max-w-4xl mx-auto flex flex-col items-center">
          {/* Badge */}
          <div className="inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full bg-emerald-100/80 border border-emerald-500/20 text-emerald-800 text-xs font-semibold mb-4 shadow-xs">
            <Activity className="w-3.5 h-3.5 text-emerald-600" />
            <span>7-Class Clinical Triage</span>
          </div>

          {/* Hero Heading with TechText Component */}
          <div className="w-full max-w-4xl h-24 sm:h-32 relative mx-auto mb-4">
            <TechText
              text="Clinical Triage & Skin Lesion Analysis"
              fontWeight={700}
              fontSize={48}
              color="#064E3B"
              accentColor="#059669"
              reveal="letter"
              dashLength={4}
              dashGap={2}
              specks={12}
            />
          </div>

          <p className="text-slate-600 text-sm sm:text-base max-w-xl mx-auto mb-6 leading-relaxed">
            Upload or photograph a skin lesion for preliminary screening and visual heatmap analysis.
          </p>

          {/* 12. Stepper Component */}
          <Stepper steps={WORKFLOW_STEPS} currentStep={previewUrl ? 2 : 1} className="mb-6" />
        </div>
      </SoftAurora>

      {/* Main Workspace Container */}
      <div className="max-w-4xl mx-auto px-4 pb-20 space-y-8">
        {/* 1. File Upload Box (Aceternity) */}
        <div className="bg-white rounded-3xl p-6 sm:p-8 shadow-xl shadow-emerald-950/5 border border-emerald-500/20">
          <FileUpload onChange={handleFilesChange} />

          {/* Action Row: Camera trigger & Cloud Toggle */}
          <div className="mt-6 pt-5 border-t border-slate-100 flex flex-col sm:flex-row items-center justify-between gap-4">
            {/* Camera Capture: live camera on laptop & phone */}
            <CameraCapture
              onCapture={(file) => handleFilesChange([file])}
              onError={(msg) => addToast?.({ type: "error", title: "Camera unavailable", message: msg })}
            />
            {previewUrl && (
              <div className="flex items-center gap-3">
                <img src={previewUrl} alt="Selected skin image" className="w-14 h-14 rounded-xl object-cover border border-emerald-200" />
                <span className="text-xs text-slate-500">Image ready for analysis</span>
              </div>
            )}
          </div>
        </div>

        {/* Optional Patient Context & Clinical Metadata */}
        <div className="bg-white/90 backdrop-blur-xs rounded-2xl p-4 sm:p-5 border border-emerald-500/20 shadow-xs">
          <button
            type="button"
            onClick={() => setShowMetadata(!showMetadata)}
            className="w-full flex items-center justify-between text-left text-xs sm:text-sm font-semibold text-emerald-900 hover:text-emerald-700 transition-colors"
          >
            <div className="flex items-center gap-2">
              <User className="w-4 h-4 text-emerald-600" />
              <span>Clinical Context & Patient Metadata (Optional)</span>
              <span className="text-[10px] font-normal px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800">
                Enhances LLM Chart Note
              </span>
            </div>
            {showMetadata ? <ChevronUp className="w-4 h-4 text-emerald-700" /> : <ChevronDown className="w-4 h-4 text-emerald-700" />}
          </button>

          {showMetadata && (
            <div className="mt-4 pt-4 border-t border-emerald-100 grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
              <div>
                <label className="block text-slate-600 font-medium mb-1">Patient Age</label>
                <input
                  type="number"
                  min="1"
                  max="120"
                  placeholder="e.g. 48"
                  value={patientAge}
                  onChange={(e) => setPatientAge(e.target.value)}
                  className="w-full px-3 py-2 rounded-xl bg-slate-50 border border-slate-200 focus:outline-hidden focus:border-emerald-500 text-slate-800"
                />
              </div>

              <div>
                <label className="block text-slate-600 font-medium mb-1">Biological Sex</label>
                <select
                  value={patientSex}
                  onChange={(e) => setPatientSex(e.target.value)}
                  className="w-full px-3 py-2 rounded-xl bg-slate-50 border border-slate-200 focus:outline-hidden focus:border-emerald-500 text-slate-800"
                >
                  <option value="">Not specified</option>
                  <option value="male">Male</option>
                  <option value="female">Female</option>
                  <option value="other">Other</option>
                </select>
              </div>

              <div>
                <label className="block text-slate-600 font-medium mb-1">Anatomical Location</label>
                <input
                  type="text"
                  maxLength={64}
                  placeholder="e.g. Upper Back, Forearm, Nose"
                  value={anatomicalSite}
                  onChange={(e) => setAnatomicalSite(e.target.value)}
                  className="w-full px-3 py-2 rounded-xl bg-slate-50 border border-slate-200 focus:outline-hidden focus:border-emerald-500 text-slate-800"
                />
              </div>

              <div className="flex items-center sm:items-end pb-2">
                <label className="flex items-center gap-2 cursor-pointer text-slate-700 select-none">
                  <input
                    type="checkbox"
                    checked={historyOfMelanoma}
                    onChange={(e) => setHistoryOfMelanoma(e.target.checked)}
                    className="w-4 h-4 text-emerald-600 rounded-sm border-slate-300 focus:ring-emerald-500"
                  />
                  <span className="font-medium">Personal or family history of melanoma</span>
                </label>
              </div>
            </div>
          )}
        </div>

        {/* 3. Stateful Analyze Button (Aceternity) */}
        <div className="flex flex-col items-center justify-center gap-2">
          <Button
            onClick={handleAnalyzeClick}
            className="w-full sm:w-auto text-sm px-8 py-3.5 shadow-xl shadow-emerald-700/25"
          >
            Run Clinical Analysis
          </Button>
          <span className="text-[11px] font-mono text-slate-400">
            {selectedFiles.length > 0 ? "Ready for inference" : "Upload an image above to start"}
          </span>
        </div>

        {/* 11. Photo Tips Bento / Spotlight Cards (React Bits) */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4 pt-4">
          <SpotlightCard>
            <div className="w-9 h-9 rounded-xl bg-emerald-50 text-emerald-700 flex items-center justify-center mb-3">
              <ShieldCheck className="w-5 h-5" />
            </div>
            <h4 className="font-heading font-bold text-sm text-slate-900 mb-1">
              Macro Focus (10-15 cm)
            </h4>
            <p className="text-xs text-slate-500 leading-relaxed">
              Ensure lesion fills 50% of the viewport with sharp, discernible borders. Avoid shaky or motion-blurred shots.
            </p>
          </SpotlightCard>

          <SpotlightCard>
            <div className="w-9 h-9 rounded-xl bg-emerald-50 text-emerald-700 flex items-center justify-center mb-3">
              <Sun className="w-5 h-5" />
            </div>
            <h4 className="font-heading font-bold text-sm text-slate-900 mb-1">
              Uniform Diffuse Light
            </h4>
            <p className="text-xs text-slate-500 leading-relaxed">
              Use bright, natural daylight. Avoid harsh direct camera flash glare or heavy surrounding cast shadows.
            </p>
          </SpotlightCard>

          <SpotlightCard>
            <div className="w-9 h-9 rounded-xl bg-emerald-50 text-emerald-700 flex items-center justify-center mb-3">
              <HelpCircle className="w-5 h-5" />
            </div>
            <h4 className="font-heading font-bold text-sm text-slate-900 mb-1">
              Clear Unobstructed Field
            </h4>
            <p className="text-xs text-slate-500 leading-relaxed">
              Gently part hair and remove bandages. Optional: place a 1-cent coin or metric ruler 1 cm alongside for scale.
            </p>
          </SpotlightCard>
        </div>

        {/* 14. Medical Disclaimer Alert (shadcn/ui Alert) */}
        <Alert variant="warning">
          <AlertTriangle className="w-4 h-4" />
          <AlertTitle>Clinical Disclaimer & Regulatory Scope</AlertTitle>
          <AlertDescription>
            DermAssist AI is an educational clinical triage assistance tool trained on the HAM10000 benchmark. It does not replace a physical dermoscopy consultation or histopathological biopsy.
          </AlertDescription>
        </Alert>
      </div>
    </div>
  );
}
