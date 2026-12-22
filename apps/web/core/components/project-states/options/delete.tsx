/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useMemo, useState } from "react";
import { observer } from "mobx-react";
import { Loader } from "lucide-react";
import { EIconSize } from "@plane/constants";
import { useTranslation } from "@plane/i18n";
import { Button } from "@plane/propel/button";
import { CloseIcon, StateGroupIcon } from "@plane/propel/icons";
// gizmo imports
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import { Tooltip } from "@plane/propel/tooltip";
import type { IState, TStateOperationsCallbacks } from "@plane/types";
import { CustomSelect, EModalPosition, EModalWidth, ModalCore } from "@plane/ui";
import { cn } from "@plane/utils";
// hooks
import { usePlatformOS } from "@/hooks/use-platform-os";

type TStateDelete = {
  totalStates: number;
  allProjectStates?: IState[];
  state: IState;
  deleteStateCallback: TStateOperationsCallbacks["deleteState"];
  shouldTrackEvents?: boolean;
};

export const StateDelete = observer(function StateDelete(props: TStateDelete) {
  const { allProjectStates = [], state, deleteStateCallback } = props;
  const { t } = useTranslation();
  // hooks
  const { isMobile } = usePlatformOS();
  // states
  const [isDeleteModal, setIsDeleteModal] = useState(false);
  const [isDelete, setIsDelete] = useState(false);
  const [replacementStateId, setReplacementStateId] = useState("");
  const [requireReplacement, setRequireReplacement] = useState(false);
  const [knownIssueCount, setKnownIssueCount] = useState(state.issue_count ?? 0);

  const replacementCandidates = useMemo(
    () => allProjectStates.filter((candidate) => candidate.id !== state.id),
    [allProjectStates, state.id]
  );

  // Block deletion only for the default state or the last remaining state in the entire project
  const isDeleteDisabled = Boolean(state.default) || (allProjectStates.length > 0 && allProjectStates.length <= 1);
  const needsReplacement = requireReplacement || (state.issue_count ?? 0) > 0;
  const displayIssueCount = Math.max(knownIssueCount, state.issue_count ?? 0);

  const openModal = () => {
    const defaultCandidate = replacementCandidates.find((s) => s.default) ?? replacementCandidates[0];
    setReplacementStateId(defaultCandidate?.id ?? "");
    setRequireReplacement((state.issue_count ?? 0) > 0);
    setKnownIssueCount(state.issue_count ?? 0);
    setIsDeleteModal(true);
  };

  const handleClose = () => {
    if (isDelete) return;
    setIsDeleteModal(false);
  };

  const handleDeleteState = async () => {
    if (isDeleteDisabled) return;
    if (needsReplacement && !replacementStateId) return;

    setIsDelete(true);

    try {
      await deleteStateCallback(state.id, needsReplacement ? replacementStateId : undefined);
      setIsDeleteModal(false);
      setToast({
        type: TOAST_TYPE.SUCCESS,
        title: t("project_settings.states.delete_modal.success"),
      });
    } catch (error) {
      const errorStatus = error as { status?: number; data?: { error?: string; issue_count?: number } };
      if (errorStatus?.status === 400) {
        if (typeof errorStatus?.data?.issue_count === "number" && errorStatus.data.issue_count > 0) {
          setRequireReplacement(true);
          setKnownIssueCount(errorStatus.data.issue_count);
          if (!replacementStateId) {
            const defaultCandidate = replacementCandidates.find((s) => s.default) ?? replacementCandidates[0];
            setReplacementStateId(defaultCandidate?.id ?? "");
          }
        }
        setToast({
          type: TOAST_TYPE.ERROR,
          title: "Ошибка!",
          message: errorStatus?.data?.error ?? t("project_settings.states.delete_modal.non_empty_error"),
        });
      } else {
        setToast({
          type: TOAST_TYPE.ERROR,
          title: "Ошибка!",
          message: t("project_settings.states.delete_modal.error"),
        });
      }
    } finally {
      setIsDelete(false);
    }
  };

  const selectedReplacement = replacementCandidates.find((candidate) => candidate.id === replacementStateId);

  return (
    <>
      <ModalCore
        isOpen={isDeleteModal}
        handleClose={handleClose}
        position={EModalPosition.CENTER}
        width={EModalWidth.LG}
      >
        <div className="flex flex-col gap-5 p-6">
          <div className="space-y-2">
            <h3 className="text-h5-medium text-primary">{t("project_settings.states.delete_modal.title")}</h3>
            <p className="text-body-xs-regular text-secondary">
              {t("project_settings.states.delete_modal.description", { name: state.name })}
            </p>
          </div>

          {needsReplacement && (
            <div className="flex flex-col gap-1.5">
              <span className="text-body-sm-medium text-tertiary">
                {t("project_settings.states.delete_modal.move_issues_label", { count: displayIssueCount })}
              </span>
              <CustomSelect
                value={replacementStateId}
                onChange={(value: string) => setReplacementStateId(value)}
                label={
                  selectedReplacement ? (
                    <span className="flex items-center gap-2 text-13">
                      <StateGroupIcon
                        stateGroup={selectedReplacement.group}
                        color={selectedReplacement.color}
                        size={EIconSize.SM}
                      />
                      <span>{selectedReplacement.name}</span>
                    </span>
                  ) : (
                    t("project_settings.states.delete_modal.select_replacement")
                  )
                }
                buttonClassName="border border-subtle bg-layer-2 !shadow-none !rounded-md"
                input
              >
                {replacementCandidates.map((candidate) => (
                  <CustomSelect.Option key={candidate.id} value={candidate.id}>
                    <span className="flex items-center gap-2 text-13">
                      <StateGroupIcon stateGroup={candidate.group} color={candidate.color} size={EIconSize.SM} />
                      <span>{candidate.name}</span>
                    </span>
                  </CustomSelect.Option>
                ))}
              </CustomSelect>
            </div>
          )}

          <div className="flex justify-end gap-2">
            <Button variant="secondary" size="lg" type="button" onClick={handleClose} disabled={isDelete}>
              {t("project_settings.states.form.cancel")}
            </Button>
            <Button
              variant="error-fill"
              size="lg"
              type="button"
              onClick={() => void handleDeleteState()}
              disabled={needsReplacement && !replacementStateId}
              loading={isDelete}
            >
              {isDelete
                ? t("project_settings.states.delete_modal.submitting")
                : t("project_settings.states.delete_modal.confirm")}
            </Button>
          </div>
        </div>
      </ModalCore>

      <button
        type="button"
        className={cn(
          "flex h-5 w-5 flex-shrink-0 cursor-pointer items-center justify-center overflow-hidden rounded-sm transition-colors focus:outline-none",
          isDeleteDisabled ? "bg-surface-2 text-secondary" : "text-danger-primary hover:bg-layer-1"
        )}
        disabled={isDeleteDisabled}
        onClick={openModal}
        aria-label={`Удалить статус ${state.name}`}
      >
        <Tooltip
          tooltipContent={
            state.default
              ? t("project_settings.states.options.cannot_delete_default")
              : allProjectStates.length <= 1
                ? t("project_settings.states.options.cannot_delete_last")
                : ""
          }
          isMobile={isMobile}
          disabled={!isDeleteDisabled}
          className="focus:outline-none"
        >
          {isDelete ? <Loader className="h-3.5 w-3.5 text-secondary" /> : <CloseIcon className="h-3.5 w-3.5" />}
        </Tooltip>
      </button>
    </>
  );
});
