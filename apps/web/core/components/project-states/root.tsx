/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useMemo, useState } from "react";
import { observer } from "mobx-react";
import useSWR from "swr";
import { Copy, Sparkles } from "lucide-react";
// components
import { EUserPermissionsLevel } from "@plane/constants";
import { useTranslation } from "@plane/i18n";
import { Button } from "@plane/propel/button";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import type { IState, TStateOperationsCallbacks } from "@plane/types";
import { EUserProjectRoles } from "@plane/types";
import { CustomSelect, EModalPosition, EModalWidth, ModalCore } from "@plane/ui";
import { ProjectStateLoader, GroupList } from "@/components/project-states";
// hooks
import { useProject } from "@/hooks/store/use-project";
import { useProjectState } from "@/hooks/store/use-project-state";
import { useUserPermissions } from "@/hooks/store/user";

type TProjectState = {
  workspaceSlug: string;
  projectId: string;
};

const DEFAULT_STATUS_PREVIEW = ["Бэклог", "Дизайн", "Разработка", "Тестирование", "Ревью", "Уточнения", "Готово"];

export const ProjectStateRoot = observer(function ProjectStateRoot(props: TProjectState) {
  const { workspaceSlug, projectId } = props;
  const { t } = useTranslation();
  // hooks
  const {
    groupedProjectStates,
    fetchProjectStates,
    createState,
    moveStatePosition,
    updateState,
    deleteState,
    applyDefaultStates,
    copyStatesFromProject,
    markStateAsDefault,
  } = useProjectState();
  const { workspaceProjectIds, getProjectById } = useProject();
  const { allowPermissions } = useUserPermissions();

  const [isApplyDefaultOpen, setIsApplyDefaultOpen] = useState(false);
  const [migrateInProgress, setMigrateInProgress] = useState(true);
  const [isApplyingDefault, setIsApplyingDefault] = useState(false);

  const [isCopyModalOpen, setIsCopyModalOpen] = useState(false);
  const [sourceProjectId, setSourceProjectId] = useState("");
  const [isCopying, setIsCopying] = useState(false);

  // derived values
  const isEditable = allowPermissions(
    [EUserProjectRoles.ADMIN],
    EUserPermissionsLevel.PROJECT,
    workspaceSlug,
    projectId
  );

  const otherProjects = useMemo(() => {
    const ids = workspaceProjectIds ?? [];
    return ids
      .filter((id) => id !== projectId)
      .map((id) => getProjectById(id))
      .filter((project): project is NonNullable<typeof project> => Boolean(project));
  }, [workspaceProjectIds, projectId, getProjectById]);

  const allProjectStates = useMemo(() => {
    if (!groupedProjectStates) return [];
    return Object.values(groupedProjectStates).flat();
  }, [groupedProjectStates]);

  // Fetching all project states
  useSWR(
    workspaceSlug && projectId ? `PROJECT_STATES_${workspaceSlug}_${projectId}` : null,
    workspaceSlug && projectId ? () => fetchProjectStates(workspaceSlug.toString(), projectId.toString()) : null,
    { revalidateIfStale: false, revalidateOnFocus: false }
  );

  // State operations callbacks
  const stateOperationsCallbacks: TStateOperationsCallbacks = useMemo(
    () => ({
      createState: async (data: Partial<IState>) => createState(workspaceSlug, projectId, data),
      updateState: async (stateId: string, data: Partial<IState>) =>
        updateState(workspaceSlug, projectId, stateId, data),
      deleteState: async (stateId: string, replacementStateId?: string) =>
        deleteState(workspaceSlug, projectId, stateId, replacementStateId),
      moveStatePosition: async (stateId: string, data: Partial<IState>) =>
        moveStatePosition(workspaceSlug, projectId, stateId, data),
      markStateAsDefault: async (stateId: string) => markStateAsDefault(workspaceSlug, projectId, stateId),
    }),
    [workspaceSlug, projectId, createState, moveStatePosition, updateState, deleteState, markStateAsDefault]
  );

  const handleApplyDefault = async () => {
    setIsApplyingDefault(true);
    try {
      await applyDefaultStates(workspaceSlug, projectId, { migrate_in_progress: migrateInProgress });
      setIsApplyDefaultOpen(false);
      setToast({
        type: TOAST_TYPE.SUCCESS,
        title: t("project_settings.states.apply_default_modal.success"),
      });
    } catch {
      setToast({
        type: TOAST_TYPE.ERROR,
        title: t("project_settings.states.apply_default_modal.error"),
      });
    } finally {
      setIsApplyingDefault(false);
    }
  };

  const handleCopyFromProject = async () => {
    if (!sourceProjectId) return;
    setIsCopying(true);
    try {
      await copyStatesFromProject(workspaceSlug, projectId, sourceProjectId);
      setIsCopyModalOpen(false);
      setSourceProjectId("");
      setToast({
        type: TOAST_TYPE.SUCCESS,
        title: t("project_settings.states.copy_from_modal.success"),
      });
    } catch {
      setToast({
        type: TOAST_TYPE.ERROR,
        title: t("project_settings.states.copy_from_modal.error"),
      });
    } finally {
      setIsCopying(false);
    }
  };

  // Loader
  if (!groupedProjectStates) return <ProjectStateLoader />;

  const selectedSourceProject = sourceProjectId ? getProjectById(sourceProjectId) : undefined;

  return (
    <div className="space-y-5">
      {isEditable && (
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Button
            variant="secondary"
            size="sm"
            type="button"
            onClick={() => {
              setMigrateInProgress(true);
              setIsApplyDefaultOpen(true);
            }}
          >
            <Sparkles className="size-3.5" />
            {t("project_settings.states.actions.apply_default")}
          </Button>
          <Button
            variant="secondary"
            size="sm"
            type="button"
            onClick={() => {
              setSourceProjectId(otherProjects[0]?.id ?? "");
              setIsCopyModalOpen(true);
            }}
          >
            <Copy className="size-3.5" />
            {t("project_settings.states.actions.copy_from_project")}
          </Button>
        </div>
      )}

      <ModalCore
        isOpen={isApplyDefaultOpen}
        handleClose={() => {
          if (!isApplyingDefault) setIsApplyDefaultOpen(false);
        }}
        position={EModalPosition.CENTER}
        width={EModalWidth.LG}
      >
        <div className="flex flex-col gap-5 p-6">
          <div className="space-y-2">
            <h3 className="text-h5-medium text-primary">{t("project_settings.states.apply_default_modal.title")}</h3>
            <p className="text-body-xs-regular text-secondary">
              {t("project_settings.states.apply_default_modal.description")}
            </p>
            <div className="flex flex-wrap gap-1.5 pt-1">
              {DEFAULT_STATUS_PREVIEW.map((name) => (
                <span
                  key={name}
                  className="rounded-full border border-subtle bg-layer-2 px-2.5 py-0.5 text-caption-sm-medium text-primary"
                >
                  {name}
                </span>
              ))}
            </div>
          </div>

          <label className="flex cursor-pointer items-start gap-2.5 rounded-md border border-subtle bg-layer-1 p-3 text-body-xs-regular text-primary">
            <input
              type="checkbox"
              checked={migrateInProgress}
              onChange={(e) => setMigrateInProgress(e.target.checked)}
              disabled={isApplyingDefault}
              className="accent-accent-primary mt-0.5 size-4 rounded border-subtle"
            />
            <span>{t("project_settings.states.apply_default_modal.migrate_in_progress")}</span>
          </label>

          <div className="flex justify-end gap-2">
            <Button
              variant="secondary"
              size="lg"
              type="button"
              onClick={() => setIsApplyDefaultOpen(false)}
              disabled={isApplyingDefault}
            >
              {t("project_settings.states.form.cancel")}
            </Button>
            <Button
              variant="primary"
              size="lg"
              type="button"
              onClick={() => void handleApplyDefault()}
              loading={isApplyingDefault}
            >
              {isApplyingDefault
                ? t("project_settings.states.apply_default_modal.submitting")
                : t("project_settings.states.apply_default_modal.confirm")}
            </Button>
          </div>
        </div>
      </ModalCore>

      <ModalCore
        isOpen={isCopyModalOpen}
        handleClose={() => {
          if (!isCopying) setIsCopyModalOpen(false);
        }}
        position={EModalPosition.CENTER}
        width={EModalWidth.LG}
      >
        <div className="flex flex-col gap-5 p-6">
          <div className="space-y-2">
            <h3 className="text-h5-medium text-primary">{t("project_settings.states.copy_from_modal.title")}</h3>
            <p className="text-body-xs-regular text-secondary">
              {t("project_settings.states.copy_from_modal.description")}
            </p>
          </div>

          <div className="flex flex-col gap-1.5">
            <span className="text-body-sm-medium text-tertiary">
              {t("project_settings.states.copy_from_modal.select_project")}
            </span>
            {otherProjects.length === 0 ? (
              <p className="rounded-md border border-dashed border-subtle bg-layer-1 px-3 py-2 text-body-xs-regular text-tertiary">
                {t("project_settings.states.copy_from_modal.no_projects")}
              </p>
            ) : (
              <CustomSelect
                value={sourceProjectId}
                onChange={(val: string) => setSourceProjectId(val)}
                label={selectedSourceProject?.name ?? t("project_settings.states.copy_from_modal.select_project")}
                buttonClassName="border border-subtle bg-layer-2 !shadow-none !rounded-md"
                input
              >
                {otherProjects.map((project) => (
                  <CustomSelect.Option key={project.id} value={project.id}>
                    {project.name} ({project.identifier})
                  </CustomSelect.Option>
                ))}
              </CustomSelect>
            )}
          </div>

          <div className="flex justify-end gap-2">
            <Button
              variant="secondary"
              size="lg"
              type="button"
              onClick={() => setIsCopyModalOpen(false)}
              disabled={isCopying}
            >
              {t("project_settings.states.form.cancel")}
            </Button>
            <Button
              variant="primary"
              size="lg"
              type="button"
              onClick={() => void handleCopyFromProject()}
              disabled={!sourceProjectId || otherProjects.length === 0}
              loading={isCopying}
            >
              {isCopying
                ? t("project_settings.states.copy_from_modal.submitting")
                : t("project_settings.states.copy_from_modal.confirm")}
            </Button>
          </div>
        </div>
      </ModalCore>

      <GroupList
        groupedStates={groupedProjectStates}
        allProjectStates={allProjectStates}
        stateOperationsCallbacks={stateOperationsCallbacks}
        isEditable={isEditable}
        shouldTrackEvents
      />
    </div>
  );
});
