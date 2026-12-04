/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useMemo, useState } from "react";
import { useForm } from "react-hook-form";
import { Link } from "react-router";
import { mutate } from "swr";
// types
import { Button } from "@plane/propel/button";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import { PlaygroundService } from "@plane/services";
import type { IFormattedInstanceConfiguration, TInstanceEmailConfigurationKeys } from "@plane/types";
// ui
import { CustomSelect } from "@plane/ui";
// components
import type { TControllerInputFormField } from "@/components/common/controller-input";
import { ControllerInput } from "@/components/common/controller-input";
// hooks
import { useInstance } from "@/hooks/store";
// local components
import { SendTestEmailModal } from "./test-email-modal";

type IInstanceEmailForm = {
  config: IFormattedInstanceConfiguration;
};

type EmailFormValues = Record<TInstanceEmailConfigurationKeys, string>;

type TEmailSecurityKeys = "EMAIL_USE_TLS" | "EMAIL_USE_SSL" | "NONE";

const EMAIL_SECURITY_OPTIONS: { [key in TEmailSecurityKeys]: string } = {
  EMAIL_USE_TLS: "TLS",
  EMAIL_USE_SSL: "SSL",
  NONE: "Без защиты почты",
};

const playgroundService = new PlaygroundService();

export function InstanceEmailForm(props: IInstanceEmailForm) {
  const { config } = props;
  // states
  const [isSendTestEmailModalOpen, setIsSendTestEmailModalOpen] = useState(false);
  const [isCheckingConnection, setIsCheckingConnection] = useState(false);
  // store hooks
  const { updateInstanceConfigurations } = useInstance();
  // form data
  const {
    handleSubmit,
    watch,
    setValue,
    reset,
    control,
    formState: { errors, isValid, isDirty, isSubmitting },
  } = useForm<EmailFormValues>({
    defaultValues: {
      EMAIL_HOST: config["EMAIL_HOST"],
      EMAIL_PORT: config["EMAIL_PORT"],
      EMAIL_HOST_USER: config["EMAIL_HOST_USER"],
      EMAIL_HOST_PASSWORD: config["EMAIL_HOST_PASSWORD"],
      EMAIL_USE_TLS: config["EMAIL_USE_TLS"],
      EMAIL_USE_SSL: config["EMAIL_USE_SSL"],
      EMAIL_FROM: config["EMAIL_FROM"],
      ENABLE_SMTP: config["ENABLE_SMTP"],
    },
  });
  const emailFormFields: TControllerInputFormField[] = [
    {
      key: "EMAIL_HOST",
      type: "text",
      label: "Хост",
      placeholder: "email.google.com",
      error: Boolean(errors.EMAIL_HOST),
      required: true,
    },
    {
      key: "EMAIL_PORT",
      type: "text",
      label: "Порт",
      placeholder: "8080",
      error: Boolean(errors.EMAIL_PORT),
      required: true,
    },
    {
      key: "EMAIL_FROM",
      type: "text",
      label: "Адрес отправителя",
      description:
        "Это адрес эл. почты, который ваши пользователи будут видеть при получении писем от этого экземпляра. Вам потребуется подтвердить этот адрес.",
      placeholder: "no-reply@projectgizmo.so",
      error: Boolean(errors.EMAIL_FROM),
      required: true,
    },
  ];

  const OptionalEmailFormFields: TControllerInputFormField[] = [
    {
      key: "EMAIL_HOST_USER",
      type: "text",
      label: "Имя пользователя",
      placeholder: "getitdone@projectgizmo.so",
      error: Boolean(errors.EMAIL_HOST_USER),
      required: false,
    },
    {
      key: "EMAIL_HOST_PASSWORD",
      type: "password",
      label: "Пароль",
      description: "Если пароль уже задан, отображается «••••••••». Оставьте без изменений, чтобы сохранить текущий.",
      placeholder: "Пароль",
      error: Boolean(errors.EMAIL_HOST_PASSWORD),
      required: false,
    },
  ];

  const onSubmit = async (formData: EmailFormValues) => {
    const payload: Partial<EmailFormValues> = { ...formData, ENABLE_SMTP: "1" };

    try {
      await updateInstanceConfigurations(payload);
      reset({
        ...formData,
        ENABLE_SMTP: "1",
        EMAIL_HOST_PASSWORD: formData.EMAIL_HOST_PASSWORD ? "••••••••" : "",
      });
      void mutate("EMAIL_NOTIFICATIONS_ADMIN_OVERVIEW");
      setToast({
        type: TOAST_TYPE.SUCCESS,
        title: "Успешно",
        message: "Настройки почты успешно обновлены",
      });
    } catch (err) {
      const message =
        err && typeof err === "object" && "error" in err && typeof (err as Record<string, unknown>).error === "string"
          ? String((err as Record<string, unknown>).error)
          : "Не удалось сохранить настройки SMTP. Проверьте введённые значения.";
      setToast({
        type: TOAST_TYPE.ERROR,
        title: "Ошибка сохранения",
        message,
      });
    }
  };

  const useTLSValue = watch("EMAIL_USE_TLS");
  const useSSLValue = watch("EMAIL_USE_SSL");
  const emailSecurityKey: TEmailSecurityKeys = useMemo(() => {
    if (useTLSValue === "1") return "EMAIL_USE_TLS";
    if (useSSLValue === "1") return "EMAIL_USE_SSL";
    return "NONE";
  }, [useTLSValue, useSSLValue]);

  const handleEmailSecurityChange = (key: TEmailSecurityKeys) => {
    if (key === "EMAIL_USE_SSL") {
      setValue("EMAIL_USE_TLS", "0", { shouldDirty: true });
      setValue("EMAIL_USE_SSL", "1", { shouldDirty: true });
    }
    if (key === "EMAIL_USE_TLS") {
      setValue("EMAIL_USE_TLS", "1", { shouldDirty: true });
      setValue("EMAIL_USE_SSL", "0", { shouldDirty: true });
    }
    if (key === "NONE") {
      setValue("EMAIL_USE_TLS", "0", { shouldDirty: true });
      setValue("EMAIL_USE_SSL", "0", { shouldDirty: true });
    }
  };

  const handleCheckConnection = async () => {
    setIsCheckingConnection(true);
    try {
      const res = await playgroundService.testSmtp({ action: "check_connection" });
      setToast({
        type: TOAST_TYPE.SUCCESS,
        title: "SMTP доступен",
        message: `${res.message || "Подключение успешно"} (${res.latency_ms ?? 0} мс)`,
      });
    } catch (err) {
      const message =
        err && typeof err === "object" && "error" in err && typeof (err as Record<string, unknown>).error === "string"
          ? String((err as Record<string, unknown>).error)
          : "Не удалось подключиться к SMTP-серверу.";
      setToast({
        type: TOAST_TYPE.ERROR,
        title: "Ошибка проверки SMTP",
        message,
      });
    } finally {
      setIsCheckingConnection(false);
    }
  };

  const needsEnableSave = config["ENABLE_SMTP"] !== "1";

  return (
    <div className="space-y-8">
      <div>
        <SendTestEmailModal isOpen={isSendTestEmailModalOpen} handleClose={() => setIsSendTestEmailModalOpen(false)} />
        <div className="grid-col grid w-full max-w-4xl grid-cols-1 items-start justify-between gap-10 lg:grid-cols-2">
          {emailFormFields.map((field) => (
            <ControllerInput
              key={field.key}
              control={control}
              type={field.type}
              name={field.key}
              label={field.label}
              description={field.description}
              placeholder={field.placeholder}
              error={field.error}
              required={field.required}
            />
          ))}
          <div className="flex flex-col gap-1">
            <h4 className="text-13 text-tertiary">Защита почты</h4>
            <CustomSelect
              value={emailSecurityKey}
              label={EMAIL_SECURITY_OPTIONS[emailSecurityKey]}
              onChange={handleEmailSecurityChange}
              buttonClassName="rounded-md border-subtle"
              input
            >
              {Object.entries(EMAIL_SECURITY_OPTIONS).map(([key, value]) => (
                <CustomSelect.Option key={key} value={key} className="w-full">
                  {value}
                </CustomSelect.Option>
              ))}
            </CustomSelect>
          </div>
        </div>
        <div className="my-6 flex flex-col gap-6 border-t border-subtle pt-4">
          <div className="flex w-full max-w-xl flex-col gap-y-10 px-1">
            <div className="mr-8 flex items-center gap-10 pt-4">
              <div className="grow">
                <div className="text-13 font-medium text-primary">Аутентификация</div>
                <div className="text-11 font-regular text-tertiary">
                  Это необязательно, но мы рекомендуем настроить имя пользователя и пароль для вашего SMTP-сервера.
                </div>
              </div>
            </div>
          </div>
          <div className="grid-col grid w-full max-w-4xl grid-cols-1 items-center justify-between gap-10 lg:grid-cols-2">
            {OptionalEmailFormFields.map((field) => (
              <ControllerInput
                key={field.key}
                control={control}
                type={field.type}
                name={field.key}
                label={field.label}
                description={field.description}
                placeholder={field.placeholder}
                error={field.error}
                required={field.required}
              />
            ))}
          </div>
        </div>
      </div>
      <div className="flex max-w-4xl flex-wrap items-center gap-3 py-1">
        <Button
          variant="primary"
          size="lg"
          onClick={handleSubmit(onSubmit)}
          loading={isSubmitting}
          disabled={!isValid || (!isDirty && !needsEnableSave)}
        >
          {isSubmitting ? "Сохранение" : needsEnableSave ? "Сохранить и включить SMTP" : "Сохранить изменения"}
        </Button>
        <Button
          variant="secondary"
          size="lg"
          onClick={() => void handleCheckConnection()}
          loading={isCheckingConnection}
          disabled={!isValid || isSubmitting}
        >
          Проверить соединение
        </Button>
        <Button
          variant="secondary"
          size="lg"
          onClick={() => setIsSendTestEmailModalOpen(true)}
          loading={isSubmitting}
          disabled={!isValid}
        >
          Отправить тестовое письмо
        </Button>
        <Link to="/playground/?tab=smtp" className="text-13 font-medium text-accent-primary hover:underline">
          Открыть SMTP Playground →
        </Link>
      </div>
    </div>
  );
}
