<?php

namespace App\Http\Controllers;

use App\Models\Contract;
use App\Models\Deal;
use App\Models\DealEvent;
use App\Models\Document;
use App\Models\DocumentApproval;
use App\Models\DocumentVersion;
use App\Models\Payment;
use App\Models\Project;
use App\Models\Purchase;
use App\Models\Todo;
use App\Support\ApiError;
use App\Support\DemoData;
use Illuminate\Support\Facades\DB;

/** Демо-объект: создать (логика в App\Support\DemoData) и удалить со всем, что к нему привязано. */
class DemoController extends Controller
{
    public function store()
    {
        return ProjectController::out(DemoData::create($this->user())->fresh());
    }

    /** Удаляет все демо-проекты и всё, что к ним привязано. */
    public function destroy()
    {
        $org = $this->org();
        $projectIds = Project::org($org)->where('is_demo', true)->pluck('id')->all();
        if (! $projectIds) {
            ApiError::abort(404, 'demo_not_found');
        }
        DB::transaction(function () use ($org, $projectIds) {
            $docIds = Document::withTrashed()->whereIn('project_id', $projectIds)->pluck('id')->all() ?: [0];
            $dealIds = Deal::withTrashed()->where('organization_id', $org)->where('is_demo', true)->pluck('id')->all() ?: [0];
            Payment::whereIn('project_id', $projectIds)->orWhereIn('document_id', $docIds)->delete();
            Todo::whereIn('project_id', $projectIds)->orWhereIn('deal_id', $dealIds)->delete();
            DealEvent::whereIn('deal_id', $dealIds)->delete();
            Deal::withTrashed()->whereIn('id', $dealIds)->forceDelete();
            DocumentApproval::whereIn('document_id', $docIds)->delete();
            DocumentVersion::whereIn('document_id', $docIds)->delete();
            Document::withTrashed()->whereIn('id', $docIds)->forceDelete();
            Purchase::withTrashed()->whereIn('project_id', $projectIds)->forceDelete();
            Contract::withTrashed()->whereIn('project_id', $projectIds)->forceDelete();
            Project::whereIn('id', $projectIds)->delete();
        });

        return $this->noContent();
    }
}
