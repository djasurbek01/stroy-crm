<?php

namespace App\Support;

/**
 * Куда вести человека из уведомления. Ссылки веб-версии вида «#/project/5/tasks» превращаются
 * в экран приложения: {screen: "project", id: 5, tab: "tasks"}.
 */
class Deeplink
{
    /** @return array{screen: string, id?: int, tab?: string}|null */
    public static function target(?string $link): ?array
    {
        $parts = array_values(array_filter(explode('/', preg_replace('/^#?\/?/', '', (string) $link))));
        if (! $parts) {
            return null;
        }
        $target = ['screen' => $parts[0]];
        if (isset($parts[1]) && ctype_digit($parts[1])) {
            $target['id'] = (int) $parts[1];
        }
        if (isset($parts[2])) {
            $target['tab'] = $parts[2];
        }

        return $target;
    }
}
