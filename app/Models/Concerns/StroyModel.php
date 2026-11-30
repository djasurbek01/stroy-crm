<?php

namespace App\Models\Concerns;

/**
 * Общее для моделей «Стройки»: поля заполняются массивом, записи организации выбираются одним вызовом.
 */
trait StroyModel
{
    public function initializeStroyModel(): void
    {
        $this->guarded = [];
    }

    /**
     * Поля с приведением 'date' храним как «Y-m-d». Laravel пишет дату вместе со временем («2026-11-28 00:00:00»):
     * MySQL (колонка DATE) время отбрасывает, а SQLite хранит строку как есть — тогда поиск по дате не находит запись.
     */
    public function setAttribute($key, $value)
    {
        parent::setAttribute($key, $value);
        if ($this->hasCast($key, ['date', 'immutable_date']) && is_string($this->attributes[$key] ?? null)) {
            $this->attributes[$key] = substr($this->attributes[$key], 0, 10);
        }

        return $this;
    }

    /** Записи одной организации. */
    public function scopeOrg($query, int $organizationId)
    {
        return $query->where($this->getTable().'.organization_id', $organizationId);
    }
}
