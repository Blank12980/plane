/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useRef, useState } from "react";
import { dropTargetForElements } from "@atlaskit/pragmatic-drag-and-drop/element/adapter";
import { observer } from "mobx-react";

// gizmo imports
import { EIconSize, STATE_TRACKER_ELEMENTS } from "@plane/constants";
import type { TDraggableData } from "@plane/constants";
import { useTranslation } from "@plane/i18n";
import { PlusIcon, StateGroupIcon, ChevronDownIcon } from "@plane/propel/icons";
import type { IState, TStateGroups, TStateOperationsCallbacks } from "@plane/types";
import { cn } from "@plane/utils";
// components
import { StateList, StateCreate } from "@/components/project-states";

type TGroupItem = {
  groupKey: TStateGroups;
  groupsExpanded: Partial<TStateGroups>[];
  groupedStates: Record<string, IState[]>;
  allProjectStates: IState[];
  states: IState[];
  stateOperationsCallbacks: TStateOperationsCallbacks;
  isEditable: boolean;
  shouldTrackEvents: boolean;
  groupItemClassName?: string;
  stateItemClassName?: string;
  handleGroupCollapse: (groupKey: TStateGroups) => void;
  handleExpand: (groupKey: TStateGroups) => void;
};

export const GroupItem = observer(function GroupItem(props: TGroupItem) {
  const {
    groupKey,
    groupedStates,
    allProjectStates,
    states,
    groupsExpanded,
    isEditable,
    stateOperationsCallbacks,
    shouldTrackEvents,
    groupItemClassName,
    stateItemClassName,
    handleExpand,
    handleGroupCollapse,
  } = props;
  // refs
  const dropElementRef = useRef<HTMLDivElement | null>(null);
  // gizmo hooks
  const { t } = useTranslation();
  // state
  const [createState, setCreateState] = useState(false);
  const [isGroupDraggedOver, setIsGroupDraggedOver] = useState(false);
  // derived values
  const currentStateExpanded = groupsExpanded.includes(groupKey);
  const shouldShowEmptyState = states.length === 0 && currentStateExpanded && !createState;
  const localizedGroupName = t(`project.state.${groupKey}`);

  useEffect(() => {
    const element = dropElementRef.current;
    if (!element || !isEditable) return;

    return dropTargetForElements({
      element,
      getData: () => ({ groupKey, id: "" }),
      canDrop: ({ source }) => {
        const sourceData = source.data as TDraggableData;
        return Boolean(sourceData?.id) && sourceData.groupKey !== groupKey;
      },
      onDragEnter: () => setIsGroupDraggedOver(true),
      onDragLeave: () => setIsGroupDraggedOver(false),
      onDrop: ({ source, location }) => {
        setIsGroupDraggedOver(false);
        // Only handle drops directly on the group container (not on a specific state item)
        if (location.current.dropTargets.length > 1) return;
        const sourceData = source.data as TDraggableData;
        if (!sourceData?.id || sourceData.groupKey === groupKey) return;
        const targetGroupStates = groupedStates[groupKey] ?? [];
        const maxSequence =
          targetGroupStates.length > 0 ? Math.max(...targetGroupStates.map((s) => s.sequence ?? 0)) : 0;
        void stateOperationsCallbacks.moveStatePosition(sourceData.id, {
          id: sourceData.id,
          group: groupKey,
          sequence: maxSequence + 15000,
        });
      },
    });
  }, [groupKey, groupedStates, isEditable, stateOperationsCallbacks]);

  return (
    <div
      className={cn(
        "space-y-1 rounded-sm border bg-surface-2 p-2 transition-all",
        isGroupDraggedOver ? "border-accent-strong ring-1 ring-accent-strong/40" : "border-subtle",
        groupItemClassName
      )}
      ref={dropElementRef}
    >
      <div className="flex items-center justify-between gap-2">
        <button
          type="button"
          className="flex w-full cursor-pointer items-center py-1 text-left"
          onClick={() => (!currentStateExpanded ? handleExpand(groupKey) : handleGroupCollapse(groupKey))}
          aria-expanded={currentStateExpanded}
        >
          <div
            className={cn(
              "flex h-5 w-5 flex-shrink-0 items-center justify-center overflow-hidden rounded-sm transition-all",
              {
                "rotate-0": currentStateExpanded,
                "-rotate-90": !currentStateExpanded,
              }
            )}
          >
            <ChevronDownIcon className="h-4 w-4" />
          </div>
          <div className="flex h-6 w-6 flex-shrink-0 items-center justify-center overflow-hidden rounded-sm">
            <StateGroupIcon stateGroup={groupKey} size={EIconSize.XL} />
          </div>
          <div className="px-1 text-14 font-medium text-secondary capitalize">{localizedGroupName}</div>
          <span className="ml-1 rounded-full bg-layer-1 px-1.5 py-0.5 text-caption-sm-medium text-tertiary">
            {states.length}
          </span>
        </button>
        <button
          type="button"
          data-ph-element={STATE_TRACKER_ELEMENTS.STATE_GROUP_ADD_BUTTON}
          className={cn(
            "flex h-6 w-6 flex-shrink-0 cursor-pointer items-center justify-center overflow-hidden rounded-sm text-accent-primary/80 transition-colors hover:bg-layer-1 hover:text-accent-primary",
            (!isEditable || createState) && "cursor-not-allowed text-placeholder hover:text-placeholder"
          )}
          onClick={() => {
            if (!createState) {
              handleExpand(groupKey);
              setCreateState(true);
            }
          }}
          disabled={!isEditable || createState}
        >
          <PlusIcon className="h-4 w-4" />
        </button>
      </div>

      {shouldShowEmptyState && (
        <div className="flex h-full flex-col items-center justify-center py-4 text-13 text-tertiary">
          <div>{t("project_settings.states.empty_state.title", { groupKey: localizedGroupName })}</div>
          {isEditable && <div>{t("project_settings.states.empty_state.description")}</div>}
        </div>
      )}

      {currentStateExpanded && (
        <div id="group-droppable-container" className="space-y-1">
          <StateList
            groupKey={groupKey}
            groupedStates={groupedStates}
            allProjectStates={allProjectStates}
            states={states}
            disabled={!isEditable}
            stateOperationsCallbacks={stateOperationsCallbacks}
            shouldTrackEvents={shouldTrackEvents}
            stateItemClassName={stateItemClassName}
          />
        </div>
      )}

      {isEditable && createState && (
        <div className="">
          <StateCreate
            groupKey={groupKey}
            handleClose={() => setCreateState(false)}
            createStateCallback={stateOperationsCallbacks.createState}
            shouldTrackEvents={shouldTrackEvents}
          />
        </div>
      )}
    </div>
  );
});
