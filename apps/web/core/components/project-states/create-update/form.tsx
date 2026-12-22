/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useState } from "react";
import { TwitterPicker } from "react-color";
import { EIconSize, STATE_GROUPS } from "@plane/constants";
import { useTranslation } from "@plane/i18n";
import { Button } from "@plane/propel/button";
import { StateGroupIcon } from "@plane/propel/icons";
import type { IState, TStateGroups } from "@plane/types";
import { CustomSelect, Popover, Input, TextArea } from "@plane/ui";

type TStateForm = {
  data: Partial<IState>;
  onSubmit: (formData: Partial<IState>) => Promise<{ status: string }>;
  onCancel: () => void;
  buttonDisabled: boolean;
  buttonTitle: string;
  showGroupSelect?: boolean;
};

function PopoverButton({ color }: { color?: string }) {
  return (
    <div
      className="group inline-flex h-5 w-5 items-center rounded-sm text-14 font-medium transition-all focus:outline-none"
      style={{
        backgroundColor: color ?? "black",
      }}
    />
  );
}

const STATE_GROUP_KEYS = Object.keys(STATE_GROUPS) as TStateGroups[];

export function StateForm(props: TStateForm) {
  const { data, onSubmit, onCancel, buttonDisabled, buttonTitle, showGroupSelect = true } = props;
  const { t } = useTranslation();
  // states
  const [formData, setFromData] = useState<Partial<IState> | undefined>(undefined);
  const [errors, setErrors] = useState<Partial<Record<keyof IState, string>> | undefined>(undefined);

  useEffect(() => {
    if (data && !formData) setFromData(data);
  }, [data, formData]);

  const handleFormData = <T extends keyof IState>(key: T, value: IState[T]) => {
    setFromData((prev) => ({ ...prev, [key]: value }));
    setErrors((prev) => ({ ...prev, [key]: "" }));
  };

  const formSubmit = async (event: React.MouseEvent<HTMLButtonElement, MouseEvent>) => {
    event.preventDefault();

    const name = formData?.name?.trim() || undefined;
    if (!formData || !name) {
      setErrors({ name: t("project_settings.states.form.name_required") });
      return;
    }

    try {
      await onSubmit({ ...formData, name });
    } catch (error) {
      console.error("Failed to submit state form", error);
    }
  };

  const selectedGroup = (formData?.group ?? data.group ?? "backlog") as TStateGroups;

  return (
    <div className="relative flex space-x-2 rounded-sm border border-subtle bg-surface-1 p-3">
      {/* color */}
      <div className="mt-2 h-full flex-shrink-0">
        <Popover button={<PopoverButton color={formData?.color} />} panelClassName="mt-4 -ml-3">
          <TwitterPicker color={formData?.color} onChange={(value) => handleFormData("color", value.hex)} />
        </Popover>
      </div>

      <div className="w-full space-y-2">
        {/* title */}
        <Input
          id="name"
          type="text"
          name="name"
          placeholder={t("project_settings.states.form.name_placeholder")}
          value={formData?.name ?? ""}
          onChange={(e) => handleFormData("name", e.target.value)}
          hasError={(errors && Boolean(errors.name)) || false}
          className="w-full"
          maxLength={100}
        />
        {errors?.name && <p className="text-caption-sm-regular text-danger-primary">{errors.name}</p>}

        {/* group selector */}
        {showGroupSelect && (
          <div className="flex flex-col gap-1">
            <span className="text-caption-sm-medium text-tertiary">
              {t("project_settings.states.form.group_label")}
            </span>
            <CustomSelect
              value={selectedGroup}
              onChange={(value: TStateGroups) => handleFormData("group", value)}
              label={
                <span className="flex items-center gap-1.5 text-13">
                  <StateGroupIcon stateGroup={selectedGroup} size={EIconSize.SM} />
                  <span>{t(`project.state.${selectedGroup}`)}</span>
                </span>
              }
              buttonClassName="border border-subtle bg-layer-2 !shadow-none !rounded-md"
              input
            >
              {STATE_GROUP_KEYS.map((groupKey) => (
                <CustomSelect.Option key={groupKey} value={groupKey}>
                  <span className="flex items-center gap-2 text-13">
                    <StateGroupIcon stateGroup={groupKey} size={EIconSize.SM} />
                    <span>{t(`project.state.${groupKey}`)}</span>
                  </span>
                </CustomSelect.Option>
              ))}
            </CustomSelect>
          </div>
        )}

        {/* description */}
        <TextArea
          id="description"
          name="description"
          placeholder={t("project_settings.states.form.description_placeholder")}
          value={formData?.description ?? ""}
          onChange={(e) => handleFormData("description", e.target.value)}
          hasError={(errors && Boolean(errors.description)) || false}
          className="min-h-14 w-full resize-none text-13"
        />

        <div className="flex items-center space-x-2">
          <Button onClick={formSubmit} variant="primary" size="lg" disabled={buttonDisabled} loading={buttonDisabled}>
            {buttonTitle}
          </Button>
          <Button type="button" variant="secondary" size="lg" disabled={buttonDisabled} onClick={onCancel}>
            {t("project_settings.states.form.cancel")}
          </Button>
        </div>
      </div>
    </div>
  );
}
