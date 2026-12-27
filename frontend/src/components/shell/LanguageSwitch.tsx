import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { setLanguage, type Language } from "@/i18n";
import { Segmented } from "@/components/ui/segmented";

// Each language by its own name, whatever the language shown.
const LANGUAGES = [{ value: "en", label: <span lang="en">English</span> },
  { value: "zh", label: <span lang="zh-CN">中文</span> }] as const;

export function LanguageSwitch({ className }: { className?: string }) {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  return (
    <Segmented label={t("ui.language.label")} options={LANGUAGES} value={i18n.language as Language} className={className}
      onValue={(value) => {
        if (value === i18n.language) return;
        void setLanguage(value).then(() =>
          // Pages not yet moved over translate when they read; read them again.
          queryClient.invalidateQueries({ predicate: (query) => !["home", "my-tasks", "freshness", "system", "search"].includes(String(query.queryKey[0])) }),
        );
      }} />
  );
}
