import type { DoctorReport } from "./doctorReport";

export const PHONE_AI_SKILLS = ["storage", "battery", "backup", "privacy", "daily", "network"] as const;

export function diagnosticPrompt(report: DoctorReport, language: string): string {
  const gib = (bytes: number) => (bytes / 1024 ** 3).toFixed(2);
  const s = report.storage;
  const metrics = [
    `captured_at: ${new Date(report.captured_at).toISOString()}`,
    `storage: ${gib(s.used_bytes)} GiB used, ${gib(s.free_bytes)} GiB free, ${s.used_percent}% used`,
    `available RAM: ${report.memory ? gib(report.memory.available_bytes) + " GiB" : "unavailable"}`,
    `battery charge (%): ${report.battery?.percent ?? "unavailable"}`,
    `battery temperature (°C): ${report.battery?.temperature_c ?? "unavailable"}`,
    `recent CPU (%): ${report.cpu_percent ?? "unavailable"}`,
    `thermal status (0–6): ${report.thermal_status ?? "unavailable"}`,
    `cached app sizes inconsistent: ${report.apps ? String(report.apps.inconsistent) : "unavailable"}`,
  ].join("\n");
  const instruction = language.toLowerCase().startsWith("ar")
    ? "حلّل هذه القياسات المحلية للهاتف بالعربية. اذكر القيود والقراءات الناقصة، واقترح خطوات تشخيص وصيانة آمنة مرتبة. لا تدّعِ اتصالًا مباشرًا بالهاتف ولا تطلب حذف البيانات أو تجاوز الصلاحيات. لا تنفّذ أي إجراء."
    : "Analyze these local phone measurements in English. Explain limitations and missing readings; propose safe prioritized diagnostic and maintenance steps. Do not claim live phone access, suggest deleting data or bypassing permissions, or execute any action.";
  return instruction + "\n\n" + metrics;
}

