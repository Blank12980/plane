/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { observer } from "mobx-react";
import { STATE_GROUPS } from "@plane/constants";
import { useTranslation } from "@plane/i18n";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import type { IState, TStateGroups, TStateOperationsCallbacks } from "@plane/types";
// components
import { StateForm } from "@/components/project-states";

type TStateCreate = {
  groupKey: TStateGroups;
  shouldTrackEvents?: boolean;
  createStateCallback: TStateOperationsCallbacks["createState"];
  handleClose: () => void;
};

export const StateCreate = observer(function StateCreate(props: TStateCreate) {
  const { groupKey, createStateCallback, handleClose } = props;
  const { t } = useTranslation();

  // states
  const [loader, setLoader] = useState(false);

  const onCancel = () => {
    setLoader(false);
    handleClose();
  };

  const onSubmit = async (formData: Partial<IState>) => {
    if (!groupKey) return { status: "error" };

    setLoader(true);
    try {
      await createStateCallback({ ...formData, group: formData.group ?? groupKey });

      setToast({
        type: TOAST_TYPE.SUCCESS,
        title: "Готово!",
        message: "Статус успешно создан.",
      });
      handleClose();
      return { status: "success" };
    } catch (error) {
      const errorStatus = error as { status?: number; data?: { error?: string } };
      if (errorStatus?.status === 400) {
        setToast({
          type: TOAST_TYPE.ERROR,
          title: "Ошибка!",
          message: "Статус с таким названием уже существует. Пожалуйста, укажите другое название.",
        });
        return { status: "already_exists" };
      } else {
        setToast({
          type: TOAST_TYPE.ERROR,
          title: "Ошибка!",
          message: errorStatus?.data?.error ?? "Не удалось создать статус. Пожалуйста, попробуйте снова.",
        });
        return { status: "error" };
      }
    } finally {
      setLoader(false);
    }
  };

  return (
    <StateForm
      data={{ name: "", description: "", color: STATE_GROUPS[groupKey].color, group: groupKey }}
      onSubmit={onSubmit}
      onCancel={onCancel}
      buttonDisabled={loader}
      buttonTitle={loader ? t("project_settings.states.form.creating") : t("project_settings.states.form.create")}
    />
  );
});
