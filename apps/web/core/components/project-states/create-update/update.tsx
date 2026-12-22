/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { observer } from "mobx-react";
import { useTranslation } from "@plane/i18n";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import type { IState, TStateOperationsCallbacks } from "@plane/types";
// components
import { StateForm } from "@/components/project-states";

type TStateUpdate = {
  state: IState;
  updateStateCallback: TStateOperationsCallbacks["updateState"];
  shouldTrackEvents: boolean;
  handleClose: () => void;
};

export const StateUpdate = observer(function StateUpdate(props: TStateUpdate) {
  const { state, updateStateCallback, handleClose } = props;
  const { t } = useTranslation();
  // states
  const [loader, setLoader] = useState(false);

  const onCancel = () => {
    setLoader(false);
    handleClose();
  };

  const onSubmit = async (formData: Partial<IState>) => {
    if (!state.id) return { status: "error" };

    setLoader(true);
    try {
      await updateStateCallback(state.id, {
        name: formData.name,
        description: formData.description,
        color: formData.color,
        group: formData.group ?? state.group,
      });
      setToast({
        type: TOAST_TYPE.SUCCESS,
        title: "Успешно!",
        message: "Статус обновлён.",
      });
      handleClose();
      return { status: "success" };
    } catch (error) {
      const errorStatus = error as { status?: number };
      if (errorStatus?.status === 400) {
        setToast({
          type: TOAST_TYPE.ERROR,
          title: "Ошибка!",
          message: "Статус с таким названием уже существует. Укажите другое название.",
        });
        return { status: "already_exists" };
      } else {
        setToast({
          type: TOAST_TYPE.ERROR,
          title: "Ошибка!",
          message: "Не удалось обновить статус. Попробуйте ещё раз.",
        });
        return { status: "error" };
      }
    } finally {
      setLoader(false);
    }
  };

  return (
    <StateForm
      data={state}
      onSubmit={onSubmit}
      onCancel={onCancel}
      buttonDisabled={loader}
      buttonTitle={loader ? t("project_settings.states.form.saving") : t("project_settings.states.form.save")}
    />
  );
});
