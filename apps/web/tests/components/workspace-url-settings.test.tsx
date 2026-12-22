import { act } from "react";
import { createRoot } from "react-dom/client";
import type { Root } from "react-dom/client";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { IWorkspace } from "@plane/types";
import { WorkspaceUrlSettings } from "@/components/workspace/settings/workspace-url-settings";

const {
  changeWorkspaceSlug,
  createSlugAlias,
  updateSlugAlias,
  deleteSlugAlias,
  makeSlugAliasPrimary,
  workspaceSlugCheck,
  fetchCurrentUserSettings,
  routerReplace,
  toast,
} = vi.hoisted(() => ({
  changeWorkspaceSlug: vi.fn(),
  createSlugAlias: vi.fn(),
  updateSlugAlias: vi.fn(),
  deleteSlugAlias: vi.fn(),
  makeSlugAliasPrimary: vi.fn(),
  workspaceSlugCheck: vi.fn(),
  fetchCurrentUserSettings: vi.fn(),
  routerReplace: vi.fn(),
  toast: vi.fn(),
}));

const translations: Record<string, string> = {
  "workspace_settings.settings.general.url_management.title": "Ссылки и редиректы пространства",
  "workspace_settings.settings.general.url_management.description": "Управление ссылками",
  "workspace_settings.settings.general.url_management.primary_url": "Основной URL",
  "workspace_settings.settings.general.url_management.change_primary": "Изменить URL",
  "workspace_settings.settings.general.url_management.copy_url": "Копировать URL",
  "workspace_settings.settings.general.url_management.aliases_title": "Дополнительные ссылки",
  "workspace_settings.settings.general.url_management.aliases_example":
    "Пример: /{alias}/browse/TRACKER-7/ → /{primary}/browse/TRACKER-7/",
  "workspace_settings.settings.general.url_management.aliases_empty": "Дополнительных ссылок пока нет.",
  "workspace_settings.settings.general.url_management.add_placeholder": "Например: pm-bogatyreva",
  "workspace_settings.settings.general.url_management.add_button": "Добавить ссылку",
  "workspace_settings.settings.general.url_management.active": "Активен",
  "workspace_settings.settings.general.url_management.inactive": "Выключен",
  "workspace_settings.settings.general.url_management.make_primary": "Сделать основным",
  "workspace_settings.settings.general.url_management.delete_alias": "Удалить",
  "workspace_settings.settings.general.url_management.change_modal.title": "Смена основного URL пространства",
  "workspace_settings.settings.general.url_management.change_modal.promote_title":
    "Сделать дополнительную ссылку основным URL",
  "workspace_settings.settings.general.url_management.change_modal.warning_title":
    "Внимание: смена основного адреса влияет на работу команды",
  "workspace_settings.settings.general.url_management.change_modal.warning_items.sessions":
    "Открытые вкладки изменятся.",
  "workspace_settings.settings.general.url_management.change_modal.warning_items.integrations":
    "Интеграции могут использовать старый slug.",
  "workspace_settings.settings.general.url_management.change_modal.warning_items.redirects":
    "Прежние ссылки перестанут открываться без редиректа.",
  "workspace_settings.settings.general.url_management.change_modal.submit": "Подтвердить смену URL",
  "workspace_settings.settings.general.url_management.change_modal.available": "URL свободен",
  "workspace_settings.settings.general.url_management.change_modal.keep_previous": "Сохранить /{slug} для редиректа",
  "workspace_settings.settings.general.url_management.change_modal.confirm_label": "Для подтверждения введите:",
  "workspace_settings.settings.general.url_management.change_modal.confirm_placeholder": "Введите {slug}",
  "workspace_settings.settings.general.url_management.delete_modal.title": "Удалить дополнительную ссылку?",
  "workspace_settings.settings.general.url_management.delete_modal.confirm": "Удалить ссылку",
  "workspace_settings.settings.general.url_management.delete_modal.description": "Удалить /{slug}/...",
  cancel: "Отмена",
};

vi.mock("@plane/i18n", () => ({
  useTranslation: () => ({
    t: (key: string, params?: Record<string, string>) => {
      let text = translations[key] ?? key;
      if (params) {
        Object.entries(params).forEach(([k, v]) => {
          text = text.replace(`{${k}}`, v);
        });
      }
      return text;
    },
  }),
}));

vi.mock("@/hooks/store/use-workspace", () => ({
  useWorkspace: () => ({
    changeWorkspaceSlug,
    createSlugAlias,
    updateSlugAlias,
    deleteSlugAlias,
    makeSlugAliasPrimary,
  }),
}));

vi.mock("@/hooks/store/user", () => ({
  useUserSettings: () => ({ fetchCurrentUserSettings }),
}));

vi.mock("@/hooks/use-app-router", () => ({
  useAppRouter: () => ({ replace: routerReplace }),
}));

vi.mock("@/services/workspace.service", () => ({
  WorkspaceService: class {
    workspaceSlugCheck = workspaceSlugCheck;
  },
}));

vi.mock("@plane/propel/toast", () => ({
  TOAST_TYPE: { SUCCESS: "success", ERROR: "error" },
  setToast: toast,
}));

vi.mock("@plane/propel/button", () => ({
  Button: ({
    children,
    onClick,
    disabled,
    type = "button",
    ...rest
  }: {
    children: React.ReactNode;
    onClick?: () => void;
    disabled?: boolean;
    type?: "button" | "submit";
    "aria-label"?: string;
  }) => (
    <button type={type} onClick={onClick} disabled={disabled} {...rest}>
      {children}
    </button>
  ),
}));

vi.mock("@plane/ui", () => ({
  Input: (props: React.InputHTMLAttributes<HTMLInputElement>) => <input {...props} />,
  ToggleSwitch: ({ value, onChange, disabled }: { value: boolean; onChange: () => void; disabled?: boolean }) => (
    <input type="checkbox" data-testid="alias-toggle" checked={value} onChange={() => onChange()} disabled={disabled} />
  ),
  EModalPosition: { CENTER: "center" },
  EModalWidth: { XL: "xl" },
  ModalCore: ({ isOpen, children }: { isOpen: boolean; children: React.ReactNode }) =>
    isOpen ? <div data-testid="modal">{children}</div> : null,
  AlertModalCore: ({
    isOpen,
    title,
    handleSubmit,
    primaryButtonText,
  }: {
    isOpen: boolean;
    title: string;
    handleSubmit: () => void;
    primaryButtonText?: { loading: string; default: string };
    secondaryButtonText?: string;
  }) =>
    isOpen ? (
      <div data-testid="alert-modal">
        <h3>{title}</h3>
        <button type="button" onClick={handleSubmit}>
          {primaryButtonText?.default}
        </button>
      </div>
    ) : null,
}));

const sampleWorkspace: IWorkspace = {
  id: "ws-1",
  name: "Gizmo",
  slug: "gizmo",
  url: "",
  logo_url: null,
  total_members: 5,
  created_by: "u-1",
  updated_by: "u-1",
  organization_size: "2-10",
  role: 20,
  timezone: "UTC",
  owner: {} as IWorkspace["owner"],
  created_at: new Date(),
  updated_at: new Date(),
  aliases: [{ id: "alias-1", slug: "pm-bogatyreva", is_active: true }],
};

let root: Root;
let container: HTMLDivElement;

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.useFakeTimers();
  vi.clearAllMocks();
  workspaceSlugCheck.mockResolvedValue({ status: true, is_own_alias: false });
  changeWorkspaceSlug.mockResolvedValue({ ...sampleWorkspace, slug: "gizmo-new" });
  fetchCurrentUserSettings.mockResolvedValue(undefined);
  createSlugAlias.mockResolvedValue({ id: "alias-2", slug: "legacy", is_active: true });
  updateSlugAlias.mockResolvedValue({ id: "alias-1", slug: "pm-bogatyreva", is_active: false });
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
});

afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const buttonByText = (text: string) =>
  [...container.querySelectorAll("button")].find((btn) => btn.textContent?.includes(text));

test("renders primary URL, alias example, and toggles/adds aliases", async () => {
  await act(async () => {
    root.render(<WorkspaceUrlSettings workspace={sampleWorkspace} isAdmin />);
  });

  expect(container.textContent).toContain("/pm-bogatyreva/browse/TRACKER-7/ → /gizmo/browse/TRACKER-7/");

  const toggle = container.querySelector('[data-testid="alias-toggle"]') as HTMLInputElement;
  await act(async () => {
    toggle.click();
  });
  expect(updateSlugAlias).toHaveBeenCalledWith("gizmo", "alias-1", { is_active: false });
});

test("primary URL change modal shows risk warnings and requires typed slug confirmation", async () => {
  await act(async () => {
    root.render(<WorkspaceUrlSettings workspace={sampleWorkspace} isAdmin />);
  });

  await act(async () => {
    buttonByText("Изменить URL")?.click();
  });

  expect(container.textContent).toContain("Внимание: смена основного адреса влияет на работу команды");

  const newSlugInput = container.querySelector('input[name="new_slug"]') as HTMLInputElement;
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
    setter?.call(newSlugInput, "gizmo-new");
    newSlugInput.dispatchEvent(new Event("input", { bubbles: true }));
    newSlugInput.dispatchEvent(new Event("change", { bubbles: true }));
  });

  await act(async () => {
    vi.advanceTimersByTime(350);
  });

  const submitBtn = buttonByText("Подтвердить смену URL") as HTMLButtonElement;
  expect(submitBtn.disabled).toBe(true);

  const confirmInput = container.querySelector('input[name="confirm_slug"]') as HTMLInputElement;
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
    setter?.call(confirmInput, "gizmo-new");
    confirmInput.dispatchEvent(new Event("input", { bubbles: true }));
    confirmInput.dispatchEvent(new Event("change", { bubbles: true }));
  });

  expect(submitBtn.disabled).toBe(false);
  await act(async () => {
    submitBtn.click();
  });

  expect(changeWorkspaceSlug).toHaveBeenCalledWith("gizmo", {
    new_slug: "gizmo-new",
    confirm_slug: "gizmo-new",
    keep_previous_as_alias: true,
  });
  expect(routerReplace).toHaveBeenCalledWith("/gizmo-new/settings");
});
