import type { DoctorReport } from "./doctorReport";

export const PHONE_AI_SKILLS = ["storage", "battery", "backup", "privacy", "daily"] as const;

export function diagnosticPrompt(report: DoctorReport, language: string, previous: readonly DoctorReport[] = []): string {
  const gib = (bytes: number) => (bytes / 1024 ** 3).toFixed(2);
  const metrics = (r: DoctorReport) => {
    const s = r.storage;
    return [
    `captured_at: ${new Date(r.captured_at).toISOString()}`,
    `storage: ${gib(s.used_bytes)} GiB used, ${gib(s.free_bytes)} GiB free, ${s.used_percent}% used`,
    `available RAM: ${r.memory ? gib(r.memory.available_bytes) + " GiB / " + gib(r.memory.total_bytes) + " GiB" : "unavailable"}`,
    `battery charge (%): ${r.battery?.percent ?? "unavailable"}`,
    `battery temperature (°C): ${r.battery?.temperature_c ?? "unavailable"}`,
    `recent CPU (%): ${r.cpu_percent ?? "unavailable"}`,
    `thermal status (0–6): ${r.thermal_status ?? "unavailable"}`,
    `cached app sizes inconsistent: ${r.apps ? String(r.apps.inconsistent) : "unavailable"}`,
    ].join("\n");
  };
  const instruction = language.toLowerCase().startsWith("ar")
    ? "حلّل هذه القياسات المحلية للهاتف بالعربية. اذكر القيود والقراءات الناقصة، واقترح خطوات تشخيص وصيانة آمنة مرتبة. لا تدّعِ اتصالًا مباشرًا بالهاتف ولا تطلب حذف البيانات أو تجاوز الصلاحيات. لا تنفّذ أي إجراء."
    : "Analyze these local phone measurements in English. Explain limitations and missing readings; propose safe prioritized diagnostic and maintenance steps. Do not claim live phone access, suggest deleting data or bypassing permissions, or execute any action.";
  return instruction + "\n\n" + [...previous.slice(-9), report].map(metrics).join("\n\n");
}

