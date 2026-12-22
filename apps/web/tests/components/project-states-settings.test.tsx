import { act } from "react";
import { createRoot } from "react-dom/client";
import type { Root } from "react-dom/client";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { IState } from "@plane/types";
import { StateDelete } from "@/components/project-states/options/delete";
import { StateForm } from "@/components/project-states/create-update/form";

const { toast } = vi.hoisted(() => ({
  toast: vi.fn(),
}));

vi.mock("@plane/i18n", () => ({
  useTranslation: () => ({
    t: (key: string, params?: Record<string, string | number>) => {
      if (params?.count !== undefined && key.includes("move_issues_label")) {
        return `Перенести задачи (${params.count}) в статус`;
      }
      if (key === "project_settings.states.delete_modal.confirm") return "Удалить";
      if (key === "project_settings.states.form.group_label") return "Группа статуса";
      if (key === "project_settings.states.form.name_placeholder") return "Название";
      if (key === "project_settings.states.form.cancel") return "Отмена";
      if (key === "project.state.started") return "В процессе";
      if (key === "project.state.backlog") return "Бэклог";
      return key;
    },
  }),
}));

vi.mock("@/hooks/use-platform-os", () => ({
  usePlatformOS: () => ({ isMobile: false }),
}));

vi.mock("@plane/propel/toast", () => ({
  TOAST_TYPE: { SUCCESS: "success", ERROR: "error" },
  setToast: toast,
}));

vi.mock("@plane/propel/tooltip", () => ({
  Tooltip: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));

vi.mock("@plane/propel/icons", () => ({
  CloseIcon: () => <span>x</span>,
  StateGroupIcon: () => <span>icon</span>,
}));

vi.mock("@plane/propel/button", () => ({
  Button: ({
    children,
    onClick,
    disabled,
    type = "button",
  }: {
    children: React.ReactNode;
    onClick?: (e: React.MouseEvent<HTMLButtonElement>) => void;
    disabled?: boolean;
    type?: "button" | "submit";
  }) => (
    <button type={type} onClick={onClick} disabled={disabled}>
      {children}
    </button>
  ),
}));

vi.mock("react-color", () => ({
  TwitterPicker: () => <div />,
}));

vi.mock("@plane/ui", () => ({
  CustomSelect: Object.assign(
    ({
      value,
      onChange,
      children,
    }: {
      value: string;
      onChange: (value: string) => void;
      children: React.ReactNode;
    }) => (
      <select data-testid="custom-select" value={value} onChange={(e) => onChange(e.target.value)}>
        {children}
      </select>
    ),
    {
      Option: ({ value, children }: { value: string; children: React.ReactNode }) => (
        <option value={value}>{typeof children === "string" ? children : value}</option>
      ),
    }
  ),
  Popover: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  Input: (props: React.InputHTMLAttributes<HTMLInputElement>) => <input {...props} />,
  TextArea: (props: React.TextareaHTMLAttributes<HTMLTextAreaElement>) => <textarea {...props} />,
  EModalPosition: { CENTER: "center" },
  EModalWidth: { LG: "lg" },
  ModalCore: ({ isOpen, children }: { isOpen: boolean; children: React.ReactNode }) =>
    isOpen ? <div data-testid="modal">{children}</div> : null,
}));

const backlog: IState = {
  id: "s-backlog",
  name: "Бэклог",
  color: "#60646C",
  group: "backlog",
  default: true,
  description: "",
  project_id: "p-1",
  workspace_id: "w-1",
  sequence: 15000,
  order: 1,
  issue_count: 0,
};

const inProgress: IState = {
  id: "s-progress",
  name: "В работе",
  color: "#F59E0B",
  group: "started",
  default: false,
  description: "",
  project_id: "p-1",
  workspace_id: "w-1",
  sequence: 30000,
  order: 1,
  issue_count: 4,
};

let root: Root;
let container: HTMLDivElement;

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.clearAllMocks();
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
});

afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
  vi.unstubAllGlobals();
});

test("StateDelete allows deleting the last state in a group and reassigns tasks", async () => {
  const deleteStateCallback = vi.fn().mockResolvedValue(undefined);
  await act(async () => {
    root.render(
      <StateDelete
        totalStates={1}
        allProjectStates={[backlog, inProgress]}
        state={inProgress}
        deleteStateCallback={deleteStateCallback}
      />
    );
  });

  const trigger = container.querySelector('button[aria-label="Удалить статус В работе"]') as HTMLButtonElement;
  expect(trigger.disabled).toBe(false);

  await act(async () => {
    trigger.click();
  });

  expect(container.textContent).toContain("Перенести задачи (4) в статус");
  const confirm = [...container.querySelectorAll("button")].find((b) => b.textContent === "Удалить")!;
  await act(async () => {
    confirm.click();
  });

  expect(deleteStateCallback).toHaveBeenCalledWith("s-progress", "s-backlog");
});

test("StateForm lets admin change state group", async () => {
  const onSubmit = vi.fn().mockResolvedValue({ status: "success" });
  await act(async () => {
    root.render(
      <StateForm
        data={{ name: "Ревью", description: "", color: "#8B5CF6", group: "started" }}
        onSubmit={onSubmit}
        onCancel={vi.fn()}
        buttonDisabled={false}
        buttonTitle="Сохранить"
      />
    );
  });

  const select = container.querySelector('[data-testid="custom-select"]') as HTMLSelectElement;
  await act(async () => {
    select.value = "backlog";
    select.dispatchEvent(new Event("change", { bubbles: true }));
  });

  const save = [...container.querySelectorAll("button")].find((b) => b.textContent === "Сохранить")!;
  await act(async () => {
    save.click();
  });

  expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ name: "Ревью", group: "backlog" }));
});
