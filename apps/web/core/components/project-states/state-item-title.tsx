/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { SetStateAction } from "react";
import { observer } from "mobx-react";
import { GripVertical } from "lucide-react";
import { EIconSize, STATE_TRACKER_ELEMENTS } from "@plane/constants";
// gizmo imports
import { useTranslation } from "@plane/i18n";
import { EditIcon, StateGroupIcon } from "@plane/propel/icons";
import type { IState, TStateOperationsCallbacks } from "@plane/types";
// local imports
import { useProjectState } from "@/hooks/store/use-project-state";
import { StateDelete, StateMarksAsDefault } from "./options";

type TBaseStateItemTitleProps = {
  stateCount: number;
  allProjectStates: IState[];
  state: IState;
  shouldShowDescription?: boolean;
  setUpdateStateModal: (value: SetStateAction<boolean>) => void;
};

type TEnabledStateItemTitleProps = TBaseStateItemTitleProps & {
  disabled: false;
  stateOperationsCallbacks: Pick<TStateOperationsCallbacks, "markStateAsDefault" | "deleteState">;
  shouldTrackEvents: boolean;
};

type TDisabledStateItemTitleProps = TBaseStateItemTitleProps & {
  disabled: true;
};

export type TStateItemTitleProps = TEnabledStateItemTitleProps | TDisabledStateItemTitleProps;

function formatTaskCount(count: number): string {
  const abs = Math.abs(count) % 100;
  const last = abs % 10;
  if (abs > 10 && abs < 20) return `${count} задач`;
  if (last > 1 && last < 5) return `${count} задачи`;
  if (last === 1) return `${count} задача`;
  return `${count} задач`;
}

export const StateItemTitle = observer(function StateItemTitle(props: TStateItemTitleProps) {
  const { stateCount, allProjectStates, setUpdateStateModal, disabled, state, shouldShowDescription = true } = props;
  const { t } = useTranslation();
  // store hooks
  const { getStatePercentageInGroup } = useProjectState();
  // derived values
  const statePercentage = getStatePercentageInGroup(state.id);
  const percentage = statePercentage ? statePercentage / 100 : undefined;
  const issueCount = state.issue_count ?? 0;

  return (
    <div className="flex w-full items-center justify-between gap-2">
      <div className="flex min-w-0 items-center gap-1 px-1">
        {/* draggable indicator */}
        {!disabled && allProjectStates.length > 1 && (
          <div className="absolute -left-1.5 hidden h-3 w-3 flex-shrink-0 cursor-pointer items-center justify-center rounded-xs bg-surface-2 text-secondary transition-colors group-hover:flex hover:text-primary">
            <GripVertical className="h-3 w-3" />
          </div>
        )}
        {/* state icon */}
        <div className="flex-shrink-0">
          <StateGroupIcon stateGroup={state.group} color={state.color} size={EIconSize.XL} percentage={percentage} />
        </div>
        {/* state title and description */}
        <div className="min-h-5 min-w-0 px-2 text-13">
          <div className="flex flex-wrap items-center gap-2">
            <h6 className="text-13 font-medium">{state.name}</h6>
            {state.default && (
              <span className="rounded-full bg-accent-primary/10 px-2 py-0.5 text-caption-sm-medium text-accent-primary">
                {t("project_settings.states.options.default_badge")}
              </span>
            )}
            {issueCount > 0 && (
              <span className="rounded-full bg-layer-2 px-2 py-0.5 text-caption-sm-regular text-tertiary">
                {formatTaskCount(issueCount)}
              </span>
            )}
          </div>
          {shouldShowDescription && state.description && <p className="text-11 text-secondary">{state.description}</p>}
        </div>
      </div>
      {!disabled && (
        <div className="hidden shrink-0 items-center gap-2 group-focus-within:flex group-hover:flex">
          {/* state mark as default option */}
          <div className="flex-shrink-0 text-11 transition-all">
            <StateMarksAsDefault
              stateId={state.id}
              isDefault={Boolean(state.default)}
              markStateAsDefaultCallback={props.stateOperationsCallbacks.markStateAsDefault}
            />
          </div>
          {/* state edit options */}
          <div className="flex items-center gap-1 transition-all">
            <button
              type="button"
              className="flex h-5 w-5 flex-shrink-0 cursor-pointer items-center justify-center overflow-hidden rounded-sm text-secondary transition-colors hover:bg-layer-1 hover:text-primary"
              onClick={() => setUpdateStateModal(true)}
              data-ph-element={STATE_TRACKER_ELEMENTS.STATE_LIST_EDIT_BUTTON}
              aria-label={`Редактировать статус ${state.name}`}
            >
              <EditIcon className="h-3 w-3" />
            </button>
            <StateDelete
              totalStates={stateCount}
              allProjectStates={allProjectStates}
              state={state}
              deleteStateCallback={props.stateOperationsCallbacks.deleteState}
              shouldTrackEvents={props.shouldTrackEvents}
            />
          </div>
        </div>
      )}
    </div>
  );
});
